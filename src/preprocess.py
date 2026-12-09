"""前置预处理引擎：情景子图筛选、三轨分流、BOM展开、FDU(3模式)、真假风险池化与成本折算。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

from src.schema import BomEdge, DrumResourceSpec, FgPlanSpec, ItemSpec, LeadTimeParams, MissionSpec, SupplyChainDataset, WarehouseZoneSpec


@dataclass
class PreprocessedNode:
    """单个活跃物料节点在特定情景下的全部预处理参数。"""

    item_id: str
    spec: ItemSpec
    regime: str  # FLOW_FDU / DISCRETE_RESERVE / ZERO_STOCK_ETO
    is_critical: bool
    critical_reason: str
    fdu: float
    fdu_std: float
    cv: float
    vf: float
    ltf: float
    direct_material_cost: float  # 元/基础单位
    h_base_yr: float  # 元/(基础单位·年)
    retest_yr_per_unit: float  # 超限慢周转年化复验费 元/(基础单位·年)
    retest_free_qty: float  # FIFO安全免复验阈值数量
    dpa_delta_yr: float  # 设库引起的年化DPA抽检成本增量 元/年
    dpa_base_yr: float  # 不设库基线年化DPA抽检成本 元/年
    net_moq: float  # (MOQ - fixed_dpa)+
    q_wave_spike: float  # 单波次最大同步齐套领料量
    t_wave_days: float  # 代表性主发射波次周期（天）
    wave_daily_rate: float  # 离散储备按波次与d_hat联动的速率 (q_wave / T_wave)
    q_res_min: int  # DISCRETE_RESERVE 设库最低整数储备量
    q_res_max: int  # DISCRETE_RESERVE 整数储备上界
    horizon_eff_qty: float  # 前瞻视界有效毛需求总量
    usable_shelf_life_days: Optional[float]  # 峰值在手覆盖天数上限 (SCRAP或RETEST DateCode)
    shelf_life_rule: str  # NONE / SCRAP / DATE_CODE
    lambda_yr: float  # 年化缓冲运维门槛费
    ltf_breakpoints: list[tuple[float, float]] = field(default_factory=list)


@dataclass
class ScenarioContext:
    """特定战略情景（A / B1 / B2 / GENERIC）预处理完成的完整上下文。"""

    scenario_name: str  # A / B1 / B2 / GENERIC
    dataset: SupplyChainDataset
    active_item_ids: list[str]  # 正向拓扑序 (RAW -> FG)
    active_rev_topo: list[str]  # 逆拓扑序 (FG -> RAW)
    active_fg_ids: list[str]
    active_mts_ids: list[str]
    active_mto_ids: list[str]
    active_edges: list[BomEdge]
    children_map: dict[str, list[BomEdge]]
    parents_map: dict[str, list[BomEdge]]
    active_missions: list[MissionSpec]
    nodes: dict[str, PreprocessedNode]
    phi: dict[str, dict[str, float]]  # phi[i][k]
    v_flow: list[str]
    v_res: list[str]
    v_eto: list[str]
    v_elig: list[str]
    v_crit: list[str]
    drum_feeding_caps: dict[str, tuple[float, list[str]]]  # drum_id -> (max_feeding_lt, child_ids)
    components: list[list[str]]
    can_decompose_components: bool
    active_revenue_wan: float  # 亿元/年 (按单套售价*年化有效需求折算) -> 这里先存万元/年及亿元/年
    active_gross_margin_wan: float  # 万元/年
    warnings: list[str] = field(default_factory=list)


def _select_active_fgs(dataset: SupplyChainDataset, scenario_name: str) -> list[str]:
    fg_ids = [iid for iid, s in dataset.items.items() if s.item_type == "FG"]
    if scenario_name == "A":
        return sorted([iid for iid in fg_ids if dataset.items[iid].business_track != "CUSTOM_HIGH_REL"])
    return sorted(fg_ids)


def _trace_ancestors(active_fgs: list[str], children_map: dict[str, list[BomEdge]]) -> set[str]:
    visited = set(active_fgs)
    stack = list(active_fgs)
    while stack:
        curr = stack.pop()
        for edge in children_map.get(curr, []):
            if edge.child_item_id not in visited:
                visited.add(edge.child_item_id)
                stack.append(edge.child_item_id)
    return visited


def _compute_fg_fdu_and_std(
    fg_id: str,
    plan: FgPlanSpec,
    item: ItemSpec,
    policy: dict[str, Any],
    delay_months: float = 0.0,
    target_delay_constellation: Optional[str] = None,
) -> tuple[float, float, float]:
    """计算单个成品的有效前瞻日均用量 FDU_fg、波次折算日均标准差 sigma_fg 及视界有效总量。"""
    mode = policy["fdu_calibration_mode"]
    theta = float(policy["blended_forward_weight_theta"])

    horizon = plan.horizon_days
    eff_qty = plan.planned_horizon_qty

    # 黑天鹅压测 1：若指定星座推迟发射，视界按实际可兑现交付窗口缩减
    if delay_months > 0.0 and target_delay_constellation and plan.demand_corr_group == target_delay_constellation:
        delay_days = delay_months * 30.0
        eff_qty = eff_qty * max(0.0, (horizon - delay_days) / horizon)

    # 版本退市截断（EOL Ramp-down）
    if plan.eol_days_remaining <= item.nominal_lt_days:
        eff_qty = 0.0
    elif plan.eol_days_remaining < horizon:
        eff_qty = eff_qty * max(0.0, plan.eol_days_remaining / horizon)

    fdu_raw = eff_qty / horizon
    if mode == "PURE_FORWARD":
        fdu_fg = fdu_raw
    elif mode == "BLENDED":
        fdu_fg = (1.0 - theta) * plan.past_adu_ref + theta * (plan.plan_fulfillment_gamma * fdu_raw)
    else:  # GAMMA_CALIBRATED (默认主力推荐)
        fdu_fg = plan.plan_fulfillment_gamma * fdu_raw

    # 非正态波次误差口径：严禁对日流水 0/N 算日标准差，须按主波次周期的计划兑现误差折算
    sigma_fg = plan.wave_error_std_qty / max(1.0, plan.wave_cycle_days)
    return fdu_fg, sigma_fg, fdu_fg * horizon


def _map_vf(cv: float, supply_tier: str, policy: dict[str, Any]) -> float:
    """结合聚合需求 CV 与供应稳定性评级映射 DDMRP 变异性系数 (VF)。"""
    low_th = policy["cv_threshold_low"]
    high_th = policy["cv_threshold_high"]
    if cv <= low_th:
        dem_score = 0
    elif cv <= high_th:
        dem_score = 1
    else:
        dem_score = 2

    sup_map = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}
    sup_score = sup_map.get(supply_tier.upper(), 1)

    # 综合评分：若需求池化后极稳且供应不太差，享受显著低 VF 红利
    avg_score = 0.6 * dem_score + 0.4 * sup_score
    if avg_score < 0.65:
        return float(policy["vf_low_val"])
    if avg_score < 1.35:
        return float(policy["vf_medium_val"])
    return float(policy["vf_high_val"])


def _map_ltf(spec: ItemSpec, policy: dict[str, Any]) -> float:
    if spec.ltf_override is not None:
        return float(spec.ltf_override)
    cat = spec.lt_category.upper()
    if cat == "SHORT":
        return float(policy["ltf_short_val"])
    if cat == "MEDIUM":
        return float(policy["ltf_medium_val"])
    if cat == "LONG":
        return float(policy["ltf_long_val"])
    if cat == "ULTRA_LONG":
        return float(policy["ltf_ultra_long_val"])
    return float(policy["ltf_medium_val"])


def build_ltf_sos2_breakpoints(max_dlt: float, policy: dict[str, Any]) -> list[tuple[float, float]]:
    """生成消除分档跳变畸变的单调连续分段线性有效提前期断点 (tau_b, F_b)。"""
    s_val = float(policy["ltf_short_val"])
    m_val = float(policy["ltf_medium_val"])
    l_val = float(policy["ltf_long_val"])
    u_val = float(policy["ltf_ultra_long_val"])

    # 各档增量边际斜率递减（凹函数），天然保证随设计提前期增加，有效提前期 w_i 严格单调递增！
    knots = [0.0, 15.0, 60.0, 180.0]
    slopes = [s_val, m_val, l_val, u_val]
    m_cap = max(float(max_dlt), 200.0)
    pts: list[tuple[float, float]] = [(0.0, 0.0)]
    cum_w = 0.0
    for idx in range(len(knots)):
        t_start = knots[idx]
        if t_start >= m_cap:
            break
        t_end = knots[idx + 1] if idx + 1 < len(knots) else m_cap
        t_end = min(t_end, m_cap)
        if t_end > t_start:
            cum_w += (t_end - t_start) * slopes[idx]
            pts.append((t_end, cum_w))
    if pts[-1][0] < m_cap:
        cum_w += (m_cap - pts[-1][0]) * u_val
        pts.append((m_cap, cum_w))
    return pts


def _find_connected_components(node_ids: list[str], edges: list[BomEdge]) -> list[list[str]]:
    adj: dict[str, set[str]] = {nid: set() for nid in node_ids}
    node_set = set(node_ids)
    for e in edges:
        if e.parent_item_id in node_set and e.child_item_id in node_set:
            adj[e.parent_item_id].add(e.child_item_id)
            adj[e.child_item_id].add(e.parent_item_id)

    visited: set[str] = set()
    comps: list[list[str]] = []
    for nid in node_ids:
        if nid in visited:
            continue
        comp = []
        stack = [nid]
        visited.add(nid)
        while stack:
            u = stack.pop()
            comp.append(u)
            for v in adj[u]:
                if v not in visited:
                    visited.add(v)
                    stack.append(v)
        comps.append(sorted(comp))
    return comps


def preprocess_scenario(
    dataset: SupplyChainDataset,
    scenario_name: str,
    delay_months_stress: float = 0.0,
    delay_constellation: Optional[str] = None,
) -> ScenarioContext:
    """针对情景 A / B1 / B2 / GENERIC 执行全部前置计算。"""
    warnings = list(dataset.warnings)
    active_fgs = _select_active_fgs(dataset, scenario_name)
    active_set = _trace_ancestors(active_fgs, dataset.children_map)

    active_topo = [iid for iid in dataset.topo_order if iid in active_set]
    active_rev_topo = [iid for iid in dataset.rev_topo_order if iid in active_set]
    active_edges = [e for e in dataset.bom_edges if e.parent_item_id in active_set and e.child_item_id in active_set]
    children_map = {iid: [e for e in dataset.children_map[iid] if e.child_item_id in active_set] for iid in active_topo}
    parents_map = {iid: [e for e in dataset.parents_map[iid] if e.parent_item_id in active_set] for iid in active_topo}

    active_mts = [fid for fid in active_fgs if dataset.items[fid].fulfillment_mode == "MTS"]
    active_mto = [fid for fid in active_fgs if dataset.items[fid].fulfillment_mode in ("MTO", "ETO")]
    active_missions = [m for m in dataset.missions if m.item_id in active_set]

    # 1. 逆拓扑序 BOM 展开 phi[i][k]
    phi: dict[str, dict[str, float]] = {iid: {fid: (1.0 if iid == fid else 0.0) for fid in active_fgs} for iid in active_topo}
    for u in active_rev_topo:
        for edge in parents_map[u]:
            p = edge.parent_item_id
            r_eff = edge.effective_ratio
            for fid in active_fgs:
                phi[u][fid] += r_eff * phi[p][fid]

    # 2. 计算成品有效 FDU、波动 std 与经济汇总
    fdu_fg: dict[str, float] = {}
    sigma_fg: dict[str, float] = {}
    eff_horizon_fg: dict[str, float] = {}
    total_rev_wan = 0.0
    total_gm_wan = 0.0
    for fid in active_fgs:
        plan = dataset.fg_plans[fid]
        item = dataset.items[fid]
        f_val, s_val, h_qty = _compute_fg_fdu_and_std(
            fid, plan, item, dataset.policy, delay_months=delay_months_stress, target_delay_constellation=delay_constellation
        )
        fdu_fg[fid] = f_val
        sigma_fg[fid] = s_val
        eff_horizon_fg[fid] = h_qty
        annual_units = f_val * 365.0
        total_rev_wan += annual_units * plan.unit_selling_price
        total_gm_wan += annual_units * plan.unit_gross_margin

        min_h = max(item.nominal_lt_days, plan.wave_cycle_days)
        if plan.horizon_days < min_h:
            warnings.append(f"成品 {fid} 的前瞻视界 ({plan.horizon_days}天) 短于主波次或提前期 ({min_h}天)，可能产生波次空窗偏误。")

    # 3. 构造成品级协方差矩阵 Sigma_FG
    n_fg = len(active_fgs)
    fg_idx = {fid: idx for idx, fid in enumerate(active_fgs)}
    sigma_mat = np.zeros((n_fg, n_fg), dtype=float)
    if dataset.factor_loadings is not None and dataset.idio_std is not None:
        # 因子结构路径
        B = dataset.factor_loadings
        sigma_mat = B @ B.T + np.diag(dataset.idio_std ** 2)
    else:
        g_idx = {g: idx for idx, g in enumerate(dataset.corr_groups)}
        for i1, f1 in enumerate(active_fgs):
            g1 = g_idx[dataset.fg_plans[f1].demand_corr_group]
            for i2, f2 in enumerate(active_fgs):
                g2 = g_idx[dataset.fg_plans[f2].demand_corr_group]
                rho = float(dataset.corr_matrix[g1, g2]) if f1 != f2 else 1.0
                sigma_mat[i1, i2] = rho * sigma_fg[f1] * sigma_fg[f2]

    # 4. 自底向上计算直接材料变动现金 c_dm（仅外购/变动外协现金）
    c_dm: dict[str, float] = {}
    for iid in active_topo:
        spec = dataset.items[iid]
        if len(children_map[iid]) == 0:
            c_dm[iid] = spec.purchase_price + spec.unit_screening_var_cost
        else:
            c_dm[iid] = spec.external_var_cost + sum(edge.effective_ratio * c_dm[edge.child_item_id] for edge in children_map[iid])

    # 5. 计算各节点聚合 FDU、风险池化 CV/VF、单波次同步领料量与三轨分流
    policy = dataset.policy
    wacc = float(policy["wacc_annual_rate"])
    flow_thresh = float(policy["flow_min_horizon_qty_threshold"])
    kappa_safe = float(policy["fifo_retest_safe_ratio"])
    default_lambda_yr = float(policy["default_lambda_yr_cost"])

    # 先按关联组整理 FG 波次，用于算节点单波次同步齐套峰值 q_wave
    corr_grp_fgs: dict[str, list[str]] = {}
    for fid in active_fgs:
        corr_grp_fgs.setdefault(dataset.fg_plans[fid].demand_corr_group, []).append(fid)

    prelim_regime: dict[str, str] = {}
    node_stats: dict[str, dict[str, Any]] = {}
    for iid in active_topo:
        spec = dataset.items[iid]
        phi_vec = np.array([phi[iid][fid] for fid in active_fgs], dtype=float)
        fdu_i = float(sum(phi[iid][fid] * fdu_fg[fid] for fid in active_fgs))
        var_i = float(phi_vec @ sigma_mat @ phi_vec) if n_fg > 0 else 0.0
        std_i = math.sqrt(max(0.0, var_i))
        cv_i = (std_i / fdu_i) if fdu_i > 1e-12 else 0.0
        h_eff_i = float(sum(phi[iid][fid] * eff_horizon_fg[fid] for fid in active_fgs))

        # 单波次最大同步齐套领料量：同一星座/火箭组内的 FG 同步触发相加，跨组取最大值
        grp_spikes = []
        grp_cycles = []
        wave_daily_rate = 0.0
        for grp, fids in corr_grp_fgs.items():
            grp_qty = sum(phi[iid][fid] * dataset.fg_plans[fid].typical_wave_qty for fid in fids)
            if grp_qty > 1e-12:
                grp_spikes.append(grp_qty)
                grp_cycles.append(min(dataset.fg_plans[fid].wave_cycle_days for fid in fids))
            for fid in fids:
                p_fg = dataset.fg_plans[fid]
                if p_fg.typical_wave_qty > 0:
                    wave_daily_rate += phi[iid][fid] * (p_fg.typical_wave_qty * p_fg.plan_fulfillment_gamma) / max(1.0, p_fg.wave_cycle_days)

        q_wave = max(grp_spikes) if grp_spikes else 0.0
        t_wave = grp_cycles[int(np.argmax(grp_spikes))] if grp_spikes else 30.0

        # 三轨自动判定
        if spec.regime_override != "AUTO":
            reg = spec.regime_override
        elif (not spec.is_eligible_buffer) or (spec.design_freeze_status != "FROZEN") or (spec.fulfillment_mode in ("MTO", "ETO")):
            reg = "ZERO_STOCK_ETO"
        elif h_eff_i < flow_thresh or (spec.nominal_lt_days >= 180.0 and spec.business_track == "CUSTOM_HIGH_REL"):
            reg = "DISCRETE_RESERVE"
        else:
            reg = "FLOW_FDU"

        prelim_regime[iid] = reg
        node_stats[iid] = {
            "fdu": fdu_i,
            "std": std_i,
            "cv": cv_i,
            "h_eff": h_eff_i,
            "q_wave": q_wave,
            "t_wave": t_wave,
            "wave_daily_rate": max(wave_daily_rate, fdu_i),
        }

    # 6. 瓶颈设备（Drum）保护规则反查（区分可存直供 vs CAP_FEEDING_LT）
    crit_reasons: dict[str, list[str]] = {iid: [] for iid in active_topo}
    for iid in active_topo:
        if dataset.items[iid].is_critical_buffer and prelim_regime[iid] != "ZERO_STOCK_ETO":
            crit_reasons[iid].append("MANUAL_CRIT")

    drum_feeding_caps: dict[str, tuple[float, list[str]]] = {}
    for rid, drum in dataset.drum_resources.items():
        # 找到经过该瓶颈的活跃自制节点
        drum_items = [iid for iid in active_topo if dataset.items[iid].drum_resource_id == rid]
        if not drum_items:
            continue
        # 沿着物理不可落地的连续 WIP 向上游穿透直找可存物料，但遇到 PENDING_ECN 停止（不穿透改版禁囤区）
        feeding_elig: set[str] = set()
        queue_check = [e.child_item_id for p in drum_items for e in children_map[p]]
        seen_wip: set[str] = set()
        while queue_check:
            cid = queue_check.pop(0)
            c_spec = dataset.items[cid]
            if not c_spec.is_eligible_buffer:
                if cid not in seen_wip:
                    seen_wip.add(cid)
                    for sub_e in children_map[cid]:
                        queue_check.append(sub_e.child_item_id)
            elif prelim_regime[cid] != "ZERO_STOCK_ETO":
                feeding_elig.add(cid)

        if drum.protection_policy == "PROTECT_DIRECT_INPUTS":
            for cid in sorted(feeding_elig):
                crit_reasons[cid].append(f"DRUM_{rid}")
        elif drum.protection_policy == "CAP_FEEDING_LT":
            # 全部直接子件（含未冻结/不可存子件）都要受喂料透传时间封顶约束
            direct_children = sorted({e.child_item_id for p in drum_items for e in children_map[p]})
            if direct_children:
                drum_feeding_caps[rid] = (drum.max_feeding_lt_days, direct_children)

    # 7. 组装全部 PreprocessedNode
    nodes: dict[str, PreprocessedNode] = {}
    for iid in active_topo:
        spec = dataset.items[iid]
        st = node_stats[iid]
        reg = prelim_regime[iid]
        fdu_i = st["fdu"]
        cv_i = st["cv"]
        vf_i = _map_vf(cv_i, spec.supply_variability_tier, policy)
        ltf_i = _map_ltf(spec, policy)

        dm_cost = c_dm[iid]
        h_base_yr = dm_cost * (wacc + spec.obsolescence_risk_rate)
        net_moq = max(0.0, spec.moq - float(spec.fixed_dpa_sample_qty))

        # 按 FIFO 驻留周期触发的年化复验费率
        if spec.expiry_action == "RETEST" and spec.retest_cycle_days > 0:
            retest_yr_per_unit = spec.retest_cost_per_unit / (spec.retest_cycle_days / 365.0)
            retest_free_qty = kappa_safe * fdu_i * spec.retest_cycle_days
        else:
            retest_yr_per_unit = 0.0
            retest_free_qty = 0.0

        # 年化批次 DPA 抽检增量成本
        dpa_base_yr = 0.0
        dpa_delta_yr = 0.0
        if spec.fixed_dpa_sample_qty > 0 and fdu_i > 1e-12:
            c_lot_dpa = spec.dpa_test_fee_per_lot + spec.fixed_dpa_sample_qty * dm_cost
            q_0_net = max(net_moq, st["q_wave"], 1.0)
            dpa_base_yr = 365.0 * fdu_i * c_lot_dpa / q_0_net
            if reg == "FLOW_FDU":
                q_1_net = max(net_moq, fdu_i * spec.order_cycle_days, fdu_i * ltf_i * spec.nominal_lt_days, 1.0)
            elif reg == "DISCRETE_RESERVE":
                q_1_net = max(net_moq, spec.discrete_wave_protect_count * st["q_wave"], 1.0)
            else:
                q_1_net = q_0_net
            dpa_delta_yr = 365.0 * fdu_i * c_lot_dpa * (1.0 / q_1_net - 1.0 / q_0_net)

        # 保质期或装星出厂年限上限
        if spec.expiry_action == "SCRAP":
            usable_sl = (spec.shelf_life_days - spec.min_remaining_shelf_life_days) * spec.shelf_life_safety_ratio
            sl_rule = "SCRAP"
        elif spec.expiry_action == "RETEST" and spec.max_date_code_years < 50:
            usable_sl = spec.max_date_code_years * 365.0
            sl_rule = "DATE_CODE"
        else:
            usable_sl = None
            sl_rule = "NONE"

        # 离散储备下界与上界
        if reg == "DISCRETE_RESERVE":
            if spec.discrete_reserve_qty_override is not None:
                q_res_min = int(spec.discrete_reserve_qty_override)
            else:
                q_res_min = int(math.ceil(max(net_moq, spec.discrete_wave_protect_count * st["q_wave"], 1.0)))
            q_res_max = max(q_res_min * 5, int(math.ceil(st["h_eff"] * 2.0 + net_moq + 20)))
            if usable_sl is not None and fdu_i > 1e-12 and (q_res_min / fdu_i) > usable_sl:
                warnings.append(
                    f"离散储备件 {iid} 最低储备量 {q_res_min} 件预计周转 {q_res_min/fdu_i:.0f} 天，超过效期/出厂年限上限 {usable_sl:.0f} 天。"
                )
        else:
            q_res_min = 0
            q_res_max = 0

        is_crit = len(crit_reasons[iid]) > 0
        lambda_yr = spec.setup_mgmt_cost_yr if spec.setup_mgmt_cost_yr is not None else default_lambda_yr

        nodes[iid] = PreprocessedNode(
            item_id=iid,
            spec=spec,
            regime=reg,
            is_critical=is_crit,
            critical_reason=";".join(crit_reasons[iid]),
            fdu=fdu_i,
            fdu_std=st["std"],
            cv=cv_i,
            vf=vf_i,
            ltf=ltf_i,
            direct_material_cost=dm_cost,
            h_base_yr=h_base_yr,
            retest_yr_per_unit=retest_yr_per_unit,
            retest_free_qty=retest_free_qty,
            dpa_delta_yr=dpa_delta_yr,
            dpa_base_yr=dpa_base_yr,
            net_moq=net_moq,
            q_wave_spike=st["q_wave"],
            t_wave_days=st["t_wave"],
            wave_daily_rate=st["wave_daily_rate"],
            q_res_min=q_res_min,
            q_res_max=q_res_max,
            horizon_eff_qty=st["h_eff"],
            usable_shelf_life_days=usable_sl,
            shelf_life_rule=sl_rule,
            lambda_yr=lambda_yr,
        )

    v_flow = [iid for iid in active_topo if nodes[iid].regime == "FLOW_FDU"]
    v_res = [iid for iid in active_topo if nodes[iid].regime == "DISCRETE_RESERVE"]
    v_eto = [iid for iid in active_topo if nodes[iid].regime == "ZERO_STOCK_ETO"]
    v_elig = v_flow + v_res
    v_crit = [iid for iid in v_elig if nodes[iid].is_critical]

    # 8. 连通分量检测与耦合判断
    comps = _find_connected_components(active_topo, active_edges)
    can_decomp = False
    if len(comps) > 1 and policy.get("max_total_buffers_kmax") is None:
        # 检查是否存在跨连通分量的共享库容约束
        comp_of = {iid: idx for idx, comp in enumerate(comps) for iid in comp}
        zone_comps: dict[str, set[int]] = {}
        for iid in v_elig:
            zid = nodes[iid].spec.warehouse_zone_id
            if zid and zid in dataset.warehouse_zones:
                zone_comps.setdefault(zid, set()).add(comp_of[iid])
        has_shared_zone = any(len(c_set) > 1 for c_set in zone_comps.values())
        can_decomp = not has_shared_zone

    return ScenarioContext(
        scenario_name=scenario_name,
        dataset=dataset,
        active_item_ids=active_topo,
        active_rev_topo=active_rev_topo,
        active_fg_ids=active_fgs,
        active_mts_ids=active_mts,
        active_mto_ids=active_mto,
        active_edges=active_edges,
        children_map=children_map,
        parents_map=parents_map,
        active_missions=active_missions,
        nodes=nodes,
        phi=phi,
        v_flow=v_flow,
        v_res=v_res,
        v_eto=v_eto,
        v_elig=v_elig,
        v_crit=v_crit,
        drum_feeding_caps=drum_feeding_caps,
        components=comps,
        can_decompose_components=can_decomp,
        active_revenue_wan=total_rev_wan,
        active_gross_margin_wan=total_gm_wan,
        warnings=warnings,
    )
