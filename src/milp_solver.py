"""Hybrid SMILP 战略库存解耦与缓冲优化求解器（优先采用 Gurobi，支持 CPLEX/HiGHS 及两阶段切平面加速）。"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csc_matrix

from src.preprocess import ScenarioContext, build_ltf_sos2_breakpoints
from src.queue_scenarios import (
    ScenarioPool,
    build_stratified_subpool,
    evaluate_dag_vectorized,
    weighted_cvar,
)


@dataclass
class BufferSolutionItem:
    """单个物料节点的优化结果明细。"""

    item_id: str
    item_name: str
    regime: str
    x: int
    d_hat_days: float
    w_eff_days: float
    rz_qty: float
    yz_qty: float
    gz_qty: float
    tor_qty: float
    toy_qty: float
    tog_qty: float
    aoh_qty: float
    peak_oh_qty: float
    q_res_qty: int
    retest_excess_qty: float
    cash_aoh_yuan: float
    annual_holding_yuan: float
    annual_retest_yuan: float
    annual_dpa_delta_yuan: float
    annual_lambda_yuan: float
    shelf_life_slack_qty: float
    shelf_life_coverage_days: float


@dataclass
class OptimizationResult:
    """完整求解结果容器。"""

    scenario_name: str
    solver_used: str
    solve_status: str
    solve_time_sec: float
    cutting_plane_rounds: int
    objective_annual_yuan: float
    annual_holding_yuan: float
    annual_retest_yuan: float
    annual_dpa_delta_yuan: float
    annual_lambda_yuan: float
    annual_overflow_yuan: float
    annual_late_penalty_yuan: float
    annual_sl_penalty_yuan: float
    annual_drum_penalty_yuan: float
    total_aoh_cash_yuan: float
    total_buffers_count: int
    x_vec: np.ndarray
    items: dict[str, BufferSolutionItem]
    mto_late_days: dict[str, float]
    mto_cvar_lt_days: dict[str, float]
    zone_peak_used: dict[str, float]
    zone_effective_cap: dict[str, float]
    zone_overflow: dict[str, float]
    drum_feeding_overflow: dict[str, float]
    warnings: list[str] = field(default_factory=list)


def check_gurobi_available() -> tuple[bool, str]:
    """检测 Gurobi 及本机授权是否可用。"""
    try:
        import gurobipy as gp

        env = gp.Env(empty=True)
        env.setParam("OutputFlag", 0)
        env.start()
        env.dispose()
        return True, "OK"
    except Exception as exc:
        return False, str(exc)


def resolve_solver_backend(preferred: str = "gurobi") -> str:
    """解析并选择可用求解器后端。"""
    pref = preferred.lower()
    if pref == "gurobi":
        ok, msg = check_gurobi_available()
        if not ok:
            raise RuntimeError(
                f"已指定求解器为 Gurobi，但 Gurobi 授权初始化失败：{msg}\n"
                "请检查 GRB_LICENSE_FILE 环境变量或将有效 gurobi.lic 置于标准授权目录；"
                "若暂时无 Gurobi 授权文件，也可在调用时显式传入 solver='auto'（将尝试 CPLEX/HiGHS）或 solver='cplex' / 'highs'。"
            )
        return "gurobi"
    if pref == "auto":
        ok, _ = check_gurobi_available()
        if ok:
            return "gurobi"
        try:
            import cplex  # noqa: F401

            return "cplex"
        except Exception:
            return "highs"
    if pref in ("cplex", "highs"):
        return pref
    raise ValueError(f"不支持的求解器选项: {preferred}")


def _solve_single_pool_gurobi(
    ctx: ScenarioContext,
    pool: ScenarioPool,
    k_max_override: Optional[int] = None,
    lambda_scale: float = 1.0,
    time_limit_sec: float = 120.0,
    mip_gap: float = 1e-4,
) -> OptimizationResult:
    """基于 gurobipy 构建并求解完整 Hybrid SMILP。"""
    import gurobipy as gp
    from gurobipy import GRB

    t0 = time.perf_counter()
    policy = ctx.dataset.policy
    risk_mode = policy.get("risk_measure_mode", "CVAR").upper()
    ltf_mode = policy.get("ltf_mode", "FIXED_TIER").upper()
    default_alpha_b = float(policy["default_alpha_batch"])
    default_alpha_c = float(policy["default_alpha_custom"])
    late_pen_def = float(policy["default_mto_late_penalty"])
    sl_pen_def = float(policy["default_sl_penalty"])
    drum_pen_def = float(policy["default_drum_penalty"])
    k_max = k_max_override if k_max_override is not None else policy.get("max_total_buffers_kmax")

    item_ids = ctx.active_item_ids
    n_items = len(item_ids)
    n_scen = pool.t_mat.shape[0]
    idx_of = {iid: i for i, iid in enumerate(item_ids)}
    weights = pool.weights

    env = gp.Env(empty=True)
    env.setParam("OutputFlag", 0)
    env.start()
    m = gp.Model(f"ddmrp_{ctx.scenario_name}", env=env)
    m.setParam("TimeLimit", time_limit_sec)
    m.setParam("MIPGap", mip_gap)

    # 1. 核心变量
    x = {}
    u = {}
    d = {}
    d_hat = {}
    w_var = {}
    rz = {}
    gz = {}
    q_res = {}
    aoh = {}
    peak_oh = {}
    e_retest = {}
    s_sl = {}
    zeta_buf = {}
    eta = {}

    for i, iid in enumerate(item_ids):
        node = ctx.nodes[iid]
        m_bar = float(pool.big_m_bar[i])
        reg = node.regime

        if reg == "ZERO_STOCK_ETO":
            x[iid] = m.addVar(lb=0.0, ub=0.0, vtype=GRB.BINARY, name=f"x_{iid}")
        elif node.is_critical or iid in ctx.active_mts_ids:
            x[iid] = m.addVar(lb=1.0, ub=1.0, vtype=GRB.BINARY, name=f"x_{iid}")
        else:
            x[iid] = m.addVar(lb=0.0, ub=1.0, vtype=GRB.BINARY, name=f"x_{iid}")

        for w in range(n_scen):
            mw = float(pool.big_m_mat[w, i])
            u[iid, w] = m.addVar(lb=0.0, ub=mw, vtype=GRB.CONTINUOUS, name=f"u_{iid}_{w}")
            d[iid, w] = m.addVar(lb=0.0, ub=mw, vtype=GRB.CONTINUOUS, name=f"d_{iid}_{w}")

        if reg != "ZERO_STOCK_ETO":
            d_hat[iid] = m.addVar(lb=0.0, ub=m_bar, vtype=GRB.CONTINUOUS, name=f"dhat_{iid}")
            aoh[iid] = m.addVar(lb=0.0, vtype=GRB.CONTINUOUS, name=f"aoh_{iid}")
            peak_oh[iid] = m.addVar(lb=0.0, vtype=GRB.CONTINUOUS, name=f"peak_{iid}")
            if node.retest_yr_per_unit > 0:
                e_retest[iid] = m.addVar(lb=0.0, vtype=GRB.CONTINUOUS, name=f"eret_{iid}")
            if node.usable_shelf_life_days is not None:
                s_sl[iid] = m.addVar(lb=0.0, vtype=GRB.CONTINUOUS, name=f"ssl_{iid}")

            if risk_mode == "CVAR":
                zeta_buf[iid] = m.addVar(lb=0.0, ub=m_bar, vtype=GRB.CONTINUOUS, name=f"zbuf_{iid}")
                for w in range(n_scen):
                    eta[iid, w] = m.addVar(lb=0.0, vtype=GRB.CONTINUOUS, name=f"eta_{iid}_{w}")

        if reg == "FLOW_FDU":
            w_var[iid] = m.addVar(lb=0.0, ub=m_bar, vtype=GRB.CONTINUOUS, name=f"w_{iid}")
            rz[iid] = m.addVar(lb=0.0, vtype=GRB.CONTINUOUS, name=f"rz_{iid}")
            gz[iid] = m.addVar(lb=0.0, vtype=GRB.CONTINUOUS, name=f"gz_{iid}")
        elif reg == "DISCRETE_RESERVE":
            q_res[iid] = m.addVar(lb=0, ub=node.q_res_max, vtype=GRB.INTEGER, name=f"qres_{iid}")

    # EXACT_VAR 场景违约变量
    z_var = {}
    if risk_mode == "EXACT_VAR":
        alpha_sys = default_alpha_b
        for w in range(n_scen):
            z_var[w] = m.addVar(lb=0.0, ub=1.0, vtype=GRB.BINARY, name=f"z_{w}")
        m.addConstr(gp.quicksum(float(weights[w]) * z_var[w] for w in range(n_scen)) <= 1.0 - alpha_sys, name="exact_var_budget")

    # MTO / ETO 交期承诺变量
    zeta_mto = {}
    xi_mto = {}
    s_late = {}
    for fid in ctx.active_mto_ids:
        m_bar = float(pool.big_m_bar[idx_of[fid]])
        s_late[fid] = m.addVar(lb=0.0, vtype=GRB.CONTINUOUS, name=f"slate_{fid}")
        if risk_mode == "CVAR":
            zeta_mto[fid] = m.addVar(lb=0.0, ub=m_bar, vtype=GRB.CONTINUOUS, name=f"zmto_{fid}")
            for w in range(n_scen):
                xi_mto[fid, w] = m.addVar(lb=0.0, vtype=GRB.CONTINUOUS, name=f"xi_{fid}_{w}")

    # 库容超容诊断变量
    s_cap = {zid: m.addVar(lb=0.0, vtype=GRB.CONTINUOUS, name=f"scap_{zid}") for zid in ctx.dataset.warehouse_zones}

    # Drum 投料时间封顶诊断变量
    s_drum = {}
    zeta_feed = {}
    psi_feed = {}
    for rid, (_, feed_cids) in ctx.drum_feeding_caps.items():
        s_drum[rid] = m.addVar(lb=0.0, vtype=GRB.CONTINUOUS, name=f"sdrum_{rid}")
        if risk_mode == "CVAR":
            for cid in feed_cids:
                m_bar_c = float(pool.big_m_bar[idx_of[cid]])
                zeta_feed[rid, cid] = m.addVar(lb=0.0, ub=m_bar_c, vtype=GRB.CONTINUOUS, name=f"zf_{rid}_{cid}")
                for w in range(n_scen):
                    psi_feed[rid, cid, w] = m.addVar(lb=0.0, vtype=GRB.CONTINUOUS, name=f"psi_{rid}_{cid}_{w}")

    # 2. 约束（1）总量预算
    if k_max is not None:
        m.addConstr(gp.quicksum(x[iid] for iid in ctx.v_elig) <= int(k_max), name="k_max_budget")

    # 约束（2）防波堤解耦递推
    for i, iid in enumerate(item_ids):
        ch_edges = ctx.children_map[iid]
        for w in range(n_scen):
            mw = float(pool.big_m_mat[w, i])
            tw = float(pool.t_mat[w, i])
            m.addConstr(u[iid, w] + d[iid, w] >= tw, name=f"lt_self_{iid}_{w}")
            for edge in ch_edges:
                cid = edge.child_item_id
                m.addConstr(u[iid, w] + d[iid, w] >= tw + u[cid, w], name=f"lt_edge_{cid}_{iid}_{w}")
            m.addConstr(u[iid, w] <= mw * (1.0 - x[iid]), name=f"dec_u_{iid}_{w}")
            m.addConstr(d[iid, w] <= mw * x[iid], name=f"dec_d_{iid}_{w}")

    # 约束（3）尾部风险聚合（CVaR 或 EXACT_VAR）
    for iid in ctx.v_elig:
        node = ctx.nodes[iid]
        i_idx = idx_of[iid]
        m_bar = float(pool.big_m_bar[i_idx])
        alpha_i = default_alpha_c if node.spec.business_track == "CUSTOM_HIGH_REL" else default_alpha_b
        m.addConstr(d_hat[iid] <= m_bar * x[iid], name=f"dhat_zero_{iid}")
        if risk_mode == "CVAR":
            inv_tail = 1.0 / max(1e-6, 1.0 - alpha_i)
            m.addConstr(
                d_hat[iid] >= zeta_buf[iid] + inv_tail * gp.quicksum(float(weights[w]) * eta[iid, w] for w in range(n_scen)),
                name=f"cvar_buf_{iid}",
            )
            for w in range(n_scen):
                m.addConstr(eta[iid, w] >= d[iid, w] - zeta_buf[iid], name=f"eta_def_{iid}_{w}")
        else:
            for w in range(n_scen):
                mw = float(pool.big_m_mat[w, i_idx])
                m.addConstr(d_hat[iid] >= d[iid, w] - mw * z_var[w], name=f"var_buf_{iid}_{w}")

    for fid in ctx.active_mto_ids:
        plan = ctx.dataset.fg_plans[fid]
        alpha_k = plan.target_confidence_alpha if plan.target_confidence_alpha is not None else (
            default_alpha_c if plan.business_track == "CUSTOM_HIGH_REL" else default_alpha_b
        )
        if risk_mode == "CVAR":
            inv_tail = 1.0 / max(1e-6, 1.0 - alpha_k)
            m.addConstr(
                zeta_mto[fid] + inv_tail * gp.quicksum(float(weights[w]) * xi_mto[fid, w] for w in range(n_scen))
                <= plan.ctt_days + s_late[fid],
                name=f"cvar_mto_{fid}",
            )
            for w in range(n_scen):
                m.addConstr(xi_mto[fid, w] >= u[fid, w] - zeta_mto[fid], name=f"xi_def_{fid}_{w}")
        else:
            f_idx = idx_of[fid]
            for w in range(n_scen):
                mw = float(pool.big_m_mat[w, f_idx])
                m.addConstr(u[fid, w] - plan.ctt_days - s_late[fid] <= mw * z_var[w], name=f"var_mto_{fid}_{w}")

    for rid, (cap_lt, feed_cids) in ctx.drum_feeding_caps.items():
        if risk_mode == "CVAR":
            inv_tail = 1.0 / max(1e-6, 1.0 - default_alpha_b)
            for cid in feed_cids:
                m.addConstr(
                    zeta_feed[rid, cid]
                    + inv_tail * gp.quicksum(float(weights[w]) * psi_feed[rid, cid, w] for w in range(n_scen))
                    <= cap_lt + s_drum[rid],
                    name=f"cvar_drum_{rid}_{cid}",
                )
                for w in range(n_scen):
                    m.addConstr(psi_feed[rid, cid, w] >= u[cid, w] - zeta_feed[rid, cid], name=f"psi_def_{rid}_{cid}_{w}")
        else:
            for cid in feed_cids:
                c_idx = idx_of[cid]
                for w in range(n_scen):
                    mw = float(pool.big_m_mat[w, c_idx])
                    m.addConstr(u[cid, w] - cap_lt - s_drum[rid] <= mw * z_var[w], name=f"var_drum_{rid}_{cid}_{w}")

    # 约束（4）双轨缓冲尺寸与驻留复验
    for iid in ctx.v_flow:
        node = ctx.nodes[iid]
        m_bar = float(pool.big_m_bar[idx_of[iid]])
        if ltf_mode == "SOS2_PIECEWISE" and node.spec.ltf_override is None:
            pts = build_ltf_sos2_breakpoints(m_bar, policy)
            node.ltf_breakpoints = pts
            b_cnt = len(pts)
            thetas = [m.addVar(lb=0.0, ub=1.0, vtype=GRB.CONTINUOUS, name=f"th_{iid}_{b}") for b in range(b_cnt)]
            m.addConstr(gp.quicksum(thetas) == x[iid], name=f"sos_sum_{iid}")
            m.addConstr(d_hat[iid] == gp.quicksum(pts[b][0] * thetas[b] for b in range(b_cnt)), name=f"sos_d_{iid}")
            m.addConstr(w_var[iid] == gp.quicksum(pts[b][1] * thetas[b] for b in range(b_cnt)), name=f"sos_w_{iid}")
            m.addSOS(GRB.SOS_TYPE2, thetas)
        else:
            m.addConstr(w_var[iid] == node.ltf * d_hat[iid], name=f"w_lin_{iid}")

        m.addConstr(rz[iid] >= node.fdu * (1.0 + node.vf) * w_var[iid], name=f"rz_lb_{iid}")
        gz_floor = max(node.net_moq, node.fdu * node.spec.order_cycle_days)
        m.addConstr(gz[iid] >= gz_floor * x[iid], name=f"gz_floor_{iid}")
        m.addConstr(gz[iid] >= node.fdu * w_var[iid], name=f"gz_dlt_{iid}")
        if node.q_wave_spike > 0:
            m.addConstr(rz[iid] + node.fdu * d_hat[iid] + gz[iid] >= node.q_wave_spike * x[iid], name=f"wave_spike_{iid}")

        m.addConstr(aoh[iid] == rz[iid] + 0.5 * gz[iid], name=f"aoh_flow_{iid}")
        m.addConstr(peak_oh[iid] == rz[iid] + gz[iid], name=f"peak_flow_{iid}")

    for iid in ctx.v_res:
        node = ctx.nodes[iid]
        m.addConstr(q_res[iid] >= node.q_res_min * x[iid], name=f"qres_min_{iid}")
        m.addConstr(q_res[iid] >= node.wave_daily_rate * d_hat[iid], name=f"qres_dhat_{iid}")
        m.addConstr(q_res[iid] <= node.q_res_max * x[iid], name=f"qres_max_{iid}")
        m.addConstr(aoh[iid] == q_res[iid], name=f"aoh_res_{iid}")
        m.addConstr(peak_oh[iid] == q_res[iid], name=f"peak_res_{iid}")

    for iid in ctx.v_elig:
        node = ctx.nodes[iid]
        if node.retest_yr_per_unit > 0:
            m.addConstr(e_retest[iid] >= aoh[iid] - node.retest_free_qty * x[iid], name=f"retest_ex_{iid}")

    # 约束（5）特种库区峰值库容约束
    for zid, zone in ctx.dataset.warehouse_zones.items():
        terms = []
        for iid in ctx.v_elig:
            node = ctx.nodes[iid]
            if node.spec.warehouse_zone_id != zid or node.spec.unit_storage_cap <= 0:
                continue
            cap_u = node.spec.unit_storage_cap
            if zone.sizing_basis == "TOG" and node.regime == "FLOW_FDU":
                terms.append(cap_u * (rz[iid] + node.fdu * d_hat[iid] + gz[iid]))
            elif zone.sizing_basis == "AOH":
                terms.append(cap_u * aoh[iid])
            else:
                terms.append(cap_u * peak_oh[iid])
        if terms:
            m.addConstr(gp.quicksum(terms) <= zone.effective_capacity + s_cap[zid], name=f"wh_cap_{zid}")

    # 约束（6）双通道保质期与装星出厂年限约束
    for iid in ctx.v_elig:
        node = ctx.nodes[iid]
        if node.usable_shelf_life_days is not None:
            m.addConstr(
                peak_oh[iid] <= node.fdu * node.usable_shelf_life_days * x[iid] + s_sl[iid],
                name=f"shelf_life_{iid}",
            )

    # 3. 目标函数（元/年）
    eps = 1e-3
    hold_expr = gp.quicksum(ctx.nodes[iid].h_base_yr * aoh[iid] for iid in ctx.v_elig)
    retest_expr = gp.quicksum(ctx.nodes[iid].retest_yr_per_unit * e_retest[iid] for iid in ctx.v_elig if ctx.nodes[iid].retest_yr_per_unit > 0)
    dpa_expr = gp.quicksum(ctx.nodes[iid].dpa_delta_yr * x[iid] for iid in ctx.v_elig)
    lambda_expr = gp.quicksum((ctx.nodes[iid].lambda_yr * lambda_scale) * x[iid] for iid in ctx.v_elig)
    overflow_expr = gp.quicksum(ctx.dataset.warehouse_zones[zid].overflow_annual_cost_per_unit * s_cap[zid] for zid in ctx.dataset.warehouse_zones)
    late_expr = gp.quicksum(
        (ctx.dataset.fg_plans[fid].late_penalty_per_day if ctx.dataset.fg_plans[fid].late_penalty_per_day is not None else late_pen_def)
        * s_late[fid]
        for fid in ctx.active_mto_ids
    )
    sl_expr = gp.quicksum(sl_pen_def * s_sl[iid] for iid in s_sl)
    drum_expr = gp.quicksum(drum_pen_def * s_drum[rid] for rid in s_drum)
    reg_expr = eps * gp.quicksum(float(weights[w]) * u[iid, w] for iid in item_ids for w in range(n_scen))

    m.setObjective(hold_expr + retest_expr + dpa_expr + lambda_expr + overflow_expr + late_expr + sl_expr + drum_expr + reg_expr, GRB.MINIMIZE)
    m.optimize()

    if m.Status not in (GRB.OPTIMAL, GRB.SUBOPTIMAL):
        raise RuntimeError(f"Gurobi 求解失败，状态码: {m.Status}")

    elapsed = time.perf_counter() - t0
    status_str = "OPTIMAL" if m.Status == GRB.OPTIMAL else "SUBOPTIMAL"

    # 提取结果
    x_vec = np.array([int(round(x[iid].X)) for iid in item_ids], dtype=int)
    u_sol = np.array([[u[iid, w].X for iid in item_ids] for w in range(n_scen)], dtype=float)
    d_sol = np.array([[d[iid, w].X for iid in item_ids] for w in range(n_scen)], dtype=float)

    sol_items: dict[str, BufferSolutionItem] = {}
    tot_hold = 0.0
    tot_retest = 0.0
    tot_dpa = 0.0
    tot_lam = 0.0
    tot_cash = 0.0

    for i, iid in enumerate(item_ids):
        node = ctx.nodes[iid]
        xi = int(x_vec[i])
        if node.regime == "ZERO_STOCK_ETO":
            sol_items[iid] = BufferSolutionItem(
                item_id=iid, item_name=node.spec.item_name, regime=node.regime, x=0,
                d_hat_days=0.0, w_eff_days=0.0, rz_qty=0.0, yz_qty=0.0, gz_qty=0.0,
                tor_qty=0.0, toy_qty=0.0, tog_qty=0.0, aoh_qty=0.0, peak_oh_qty=0.0,
                q_res_qty=0, retest_excess_qty=0.0, cash_aoh_yuan=0.0,
                annual_holding_yuan=0.0, annual_retest_yuan=0.0, annual_dpa_delta_yuan=0.0,
                annual_lambda_yuan=0.0, shelf_life_slack_qty=0.0, shelf_life_coverage_days=0.0,
            )
            continue

        dh = float(d_hat[iid].X)
        aoh_v = float(aoh[iid].X)
        peak_v = float(peak_oh[iid].X)
        eret_v = float(e_retest[iid].X) if iid in e_retest else 0.0
        ssl_v = float(s_sl[iid].X) if iid in s_sl else 0.0

        if node.regime == "FLOW_FDU":
            wv = float(w_var[iid].X)
            rz_v = float(rz[iid].X)
            gz_v = float(gz[iid].X)
            yz_v = node.fdu * dh
            qr_v = 0
        else:
            wv = dh
            rz_v = float(q_res[iid].X)
            gz_v = 0.0
            yz_v = 0.0
            qr_v = int(round(q_res[iid].X))

        cash_v = aoh_v * node.direct_material_cost
        hold_v = aoh_v * node.h_base_yr
        ret_v = eret_v * node.retest_yr_per_unit
        dpa_v = node.dpa_delta_yr * xi
        lam_v = (node.lambda_yr * lambda_scale) * xi

        tot_cash += cash_v
        tot_hold += hold_v
        tot_retest += ret_v
        tot_dpa += dpa_v
        tot_lam += lam_v

        sl_cov = (peak_v / node.fdu) if node.fdu > 1e-12 else 0.0
        sol_items[iid] = BufferSolutionItem(
            item_id=iid, item_name=node.spec.item_name, regime=node.regime, x=xi,
            d_hat_days=dh, w_eff_days=wv, rz_qty=rz_v, yz_qty=yz_v, gz_qty=gz_v,
            tor_qty=rz_v, toy_qty=rz_v + yz_v, tog_qty=rz_v + yz_v + gz_v,
            aoh_qty=aoh_v, peak_oh_qty=peak_v, q_res_qty=qr_v, retest_excess_qty=eret_v,
            cash_aoh_yuan=cash_v, annual_holding_yuan=hold_v, annual_retest_yuan=ret_v,
            annual_dpa_delta_yuan=dpa_v, annual_lambda_yuan=lam_v,
            shelf_life_slack_qty=ssl_v, shelf_life_coverage_days=sl_cov,
        )

    zone_used = {}
    zone_cap = {}
    zone_ov = {}
    tot_ov = 0.0
    for zid, zone in ctx.dataset.warehouse_zones.items():
        used = 0.0
        for iid in ctx.v_elig:
            node = ctx.nodes[iid]
            if node.spec.warehouse_zone_id == zid:
                si = sol_items[iid]
                if zone.sizing_basis == "TOG" and node.regime == "FLOW_FDU":
                    basis_qty = si.tog_qty
                elif zone.sizing_basis == "AOH":
                    basis_qty = si.aoh_qty
                else:
                    basis_qty = si.peak_oh_qty
                used += node.spec.unit_storage_cap * basis_qty
        ov = float(s_cap[zid].X)
        zone_used[zid] = used
        zone_cap[zid] = zone.effective_capacity
        zone_ov[zid] = ov
        tot_ov += ov * zone.overflow_annual_cost_per_unit

    mto_late = {fid: float(s_late[fid].X) for fid in ctx.active_mto_ids}
    mto_cvar = {}
    tot_late_pen = 0.0
    for fid in ctx.active_mto_ids:
        plan = ctx.dataset.fg_plans[fid]
        alpha_k = plan.target_confidence_alpha if plan.target_confidence_alpha is not None else (
            default_alpha_c if plan.business_track == "CUSTOM_HIGH_REL" else default_alpha_b
        )
        mto_cvar[fid] = weighted_cvar(u_sol[:, idx_of[fid]], weights, alpha_k)
        pen = plan.late_penalty_per_day if plan.late_penalty_per_day is not None else late_pen_def
        tot_late_pen += pen * mto_late[fid]

    tot_sl_pen = sum(sl_pen_def * float(s_sl[iid].X) for iid in s_sl)
    drum_ov = {rid: float(s_drum[rid].X) for rid in s_drum}
    tot_drum_pen = sum(drum_pen_def * v for v in drum_ov.values())

    env.dispose()
    return OptimizationResult(
        scenario_name=ctx.scenario_name,
        solver_used="Gurobi",
        solve_status=status_str,
        solve_time_sec=elapsed,
        cutting_plane_rounds=0,
        objective_annual_yuan=float(m.ObjVal),
        annual_holding_yuan=tot_hold,
        annual_retest_yuan=tot_retest,
        annual_dpa_delta_yuan=tot_dpa,
        annual_lambda_yuan=tot_lam,
        annual_overflow_yuan=tot_ov,
        annual_late_penalty_yuan=tot_late_pen,
        annual_sl_penalty_yuan=tot_sl_pen,
        annual_drum_penalty_yuan=tot_drum_pen,
        total_aoh_cash_yuan=tot_cash,
        total_buffers_count=int(sum(x_vec)),
        x_vec=x_vec,
        items=sol_items,
        mto_late_days=mto_late,
        mto_cvar_lt_days=mto_cvar,
        zone_peak_used=zone_used,
        zone_effective_cap=zone_cap,
        zone_overflow=zone_ov,
        drum_feeding_overflow=drum_ov,
        warnings=list(ctx.warnings) + list(pool.warnings),
    )


def _solve_single_pool_matrix_milp(
    ctx: ScenarioContext,
    pool: ScenarioPool,
    backend: str = "cplex",
    k_max_override: Optional[int] = None,
    lambda_scale: float = 1.0,
    time_limit_sec: float = 120.0,
    mip_gap: float = 1e-4,
) -> OptimizationResult:
    """构建标准稀疏矩阵形式的 Hybrid SMILP，支持 CPLEX 与 SciPy/HiGHS 双后端。"""
    t0 = time.perf_counter()
    policy = ctx.dataset.policy
    risk_mode = policy.get("risk_measure_mode", "CVAR").upper()
    ltf_mode = policy.get("ltf_mode", "FIXED_TIER").upper()
    default_alpha_b = float(policy["default_alpha_batch"])
    default_alpha_c = float(policy["default_alpha_custom"])
    late_pen_def = float(policy["default_mto_late_penalty"])
    sl_pen_def = float(policy["default_sl_penalty"])
    drum_pen_def = float(policy["default_drum_penalty"])
    k_max = k_max_override if k_max_override is not None else policy.get("max_total_buffers_kmax")

    item_ids = ctx.active_item_ids
    n_items = len(item_ids)
    n_scen = pool.t_mat.shape[0]
    idx_of = {iid: i for i, iid in enumerate(item_ids)}
    weights = pool.weights

    # 变量索引注册表
    col_names: list[str] = []
    lb: list[float] = []
    ub: list[float] = []
    vtype: list[str] = []  # 'B', 'I', 'C'
    obj: list[float] = []

    def add_var(name: str, low: float, high: float, vt: str, cost: float = 0.0) -> int:
        idx = len(col_names)
        col_names.append(name)
        lb.append(low)
        ub.append(high)
        vtype.append(vt)
        obj.append(cost)
        return idx

    x_idx: dict[str, int] = {}
    u_idx: dict[tuple[str, int], int] = {}
    d_idx: dict[tuple[str, int], int] = {}
    dhat_idx: dict[str, int] = {}
    w_idx: dict[str, int] = {}
    rz_idx: dict[str, int] = {}
    gz_idx: dict[str, int] = {}
    qres_idx: dict[str, int] = {}
    aoh_idx: dict[str, int] = {}
    peak_idx: dict[str, int] = {}
    eret_idx: dict[str, int] = {}
    ssl_idx: dict[str, int] = {}
    zbuf_idx: dict[str, int] = {}
    eta_idx: dict[tuple[str, int], int] = {}
    sos_theta_idx: dict[str, list[int]] = {}
    sos_bin_idx: dict[str, list[int]] = {}

    eps = 1e-3
    for i, iid in enumerate(item_ids):
        node = ctx.nodes[iid]
        reg = node.regime
        m_bar = float(pool.big_m_bar[i])

        if reg == "ZERO_STOCK_ETO":
            x_idx[iid] = add_var(f"x_{iid}", 0.0, 0.0, "B", 0.0)
        else:
            low_x = 1.0 if (node.is_critical or iid in ctx.active_mts_ids) else 0.0
            x_cost = node.dpa_delta_yr + node.lambda_yr * lambda_scale
            x_idx[iid] = add_var(f"x_{iid}", low_x, 1.0, "B", x_cost)

        for w in range(n_scen):
            mw = float(pool.big_m_mat[w, i])
            u_idx[iid, w] = add_var(f"u_{iid}_{w}", 0.0, mw, "C", eps * float(weights[w]))
            d_idx[iid, w] = add_var(f"d_{iid}_{w}", 0.0, mw, "C", 0.0)

        if reg != "ZERO_STOCK_ETO":
            dhat_idx[iid] = add_var(f"dhat_{iid}", 0.0, m_bar, "C", 0.0)
            aoh_idx[iid] = add_var(f"aoh_{iid}", 0.0, np.inf, "C", node.h_base_yr)
            peak_idx[iid] = add_var(f"peak_{iid}", 0.0, np.inf, "C", 0.0)
            if node.retest_yr_per_unit > 0:
                eret_idx[iid] = add_var(f"eret_{iid}", 0.0, np.inf, "C", node.retest_yr_per_unit)
            if node.usable_shelf_life_days is not None:
                ssl_idx[iid] = add_var(f"ssl_{iid}", 0.0, np.inf, "C", sl_pen_def)

            if risk_mode == "CVAR":
                zbuf_idx[iid] = add_var(f"zbuf_{iid}", 0.0, m_bar, "C", 0.0)
                for w in range(n_scen):
                    eta_idx[iid, w] = add_var(f"eta_{iid}_{w}", 0.0, np.inf, "C", 0.0)

        if reg == "FLOW_FDU":
            w_idx[iid] = add_var(f"w_{iid}", 0.0, m_bar, "C", 0.0)
            rz_idx[iid] = add_var(f"rz_{iid}", 0.0, np.inf, "C", 0.0)
            gz_idx[iid] = add_var(f"gz_{iid}", 0.0, np.inf, "C", 0.0)
            if ltf_mode == "SOS2_PIECEWISE" and node.spec.ltf_override is None:
                pts = build_ltf_sos2_breakpoints(m_bar, policy)
                node.ltf_breakpoints = pts
                sos_theta_idx[iid] = [add_var(f"th_{iid}_{b}", 0.0, 1.0, "C", 0.0) for b in range(len(pts))]
                sos_bin_idx[iid] = [add_var(f"yb_{iid}_{b}", 0.0, 1.0, "B", 0.0) for b in range(len(pts) - 1)]
        elif reg == "DISCRETE_RESERVE":
            qres_idx[iid] = add_var(f"qres_{iid}", 0.0, float(node.q_res_max), "I", 0.0)

    z_idx: dict[int, int] = {}
    if risk_mode == "EXACT_VAR":
        for w in range(n_scen):
            z_idx[w] = add_var(f"z_{w}", 0.0, 1.0, "B", 0.0)

    zmto_idx: dict[str, int] = {}
    ximto_idx: dict[tuple[str, int], int] = {}
    slate_idx: dict[str, int] = {}
    for fid in ctx.active_mto_ids:
        m_bar = float(pool.big_m_bar[idx_of[fid]])
        plan = ctx.dataset.fg_plans[fid]
        pen = plan.late_penalty_per_day if plan.late_penalty_per_day is not None else late_pen_def
        slate_idx[fid] = add_var(f"slate_{fid}", 0.0, np.inf, "C", pen)
        if risk_mode == "CVAR":
            zmto_idx[fid] = add_var(f"zmto_{fid}", 0.0, m_bar, "C", 0.0)
            for w in range(n_scen):
                ximto_idx[fid, w] = add_var(f"xi_{fid}_{w}", 0.0, np.inf, "C", 0.0)

    scap_idx: dict[str, int] = {
        zid: add_var(f"scap_{zid}", 0.0, np.inf, "C", zone.overflow_annual_cost_per_unit)
        for zid, zone in ctx.dataset.warehouse_zones.items()
    }

    sdrum_idx: dict[str, int] = {}
    zfeed_idx: dict[tuple[str, str], int] = {}
    psifeed_idx: dict[tuple[str, str, int], int] = {}
    for rid, (_, feed_cids) in ctx.drum_feeding_caps.items():
        sdrum_idx[rid] = add_var(f"sdrum_{rid}", 0.0, np.inf, "C", drum_pen_def)
        if risk_mode == "CVAR":
            for cid in feed_cids:
                m_bar_c = float(pool.big_m_bar[idx_of[cid]])
                zfeed_idx[rid, cid] = add_var(f"zf_{rid}_{cid}", 0.0, m_bar_c, "C", 0.0)
                for w in range(n_scen):
                    psifeed_idx[rid, cid, w] = add_var(f"psi_{rid}_{cid}_{w}", 0.0, np.inf, "C", 0.0)

    # 稀疏约束矩阵构建器
    rows_idx: list[int] = []
    cols_idx: list[int] = []
    vals: list[float] = []
    con_lb: list[float] = []
    con_ub: list[float] = []

    def add_constr(terms: list[tuple[int, float]], low: float, high: float):
        r = len(con_lb)
        for c, v in terms:
            if abs(v) > 0:
                rows_idx.append(r)
                cols_idx.append(c)
                vals.append(float(v))
        con_lb.append(low)
        con_ub.append(high)

    if k_max is not None:
        add_constr([(x_idx[iid], 1.0) for iid in ctx.v_elig], -np.inf, float(k_max))

    if risk_mode == "EXACT_VAR":
        add_constr([(z_idx[w], float(weights[w])) for w in range(n_scen)], -np.inf, 1.0 - default_alpha_b)

    for i, iid in enumerate(item_ids):
        ch_edges = ctx.children_map[iid]
        xi = x_idx[iid]
        for w in range(n_scen):
            mw = float(pool.big_m_mat[w, i])
            tw = float(pool.t_mat[w, i])
            uiw = u_idx[iid, w]
            diw = d_idx[iid, w]
            add_constr([(uiw, 1.0), (diw, 1.0)], tw, np.inf)
            for edge in ch_edges:
                ucw = u_idx[edge.child_item_id, w]
                add_constr([(uiw, 1.0), (diw, 1.0), (ucw, -1.0)], tw, np.inf)
            add_constr([(uiw, 1.0), (xi, mw)], -np.inf, mw)
            add_constr([(diw, 1.0), (xi, -mw)], -np.inf, 0.0)

    for iid in ctx.v_elig:
        node = ctx.nodes[iid]
        i_idx = idx_of[iid]
        m_bar = float(pool.big_m_bar[i_idx])
        alpha_i = default_alpha_c if node.spec.business_track == "CUSTOM_HIGH_REL" else default_alpha_b
        add_constr([(dhat_idx[iid], 1.0), (x_idx[iid], -m_bar)], -np.inf, 0.0)
        if risk_mode == "CVAR":
            inv_tail = 1.0 / max(1e-6, 1.0 - alpha_i)
            terms = [(dhat_idx[iid], 1.0), (zbuf_idx[iid], -1.0)]
            terms.extend((eta_idx[iid, w], -inv_tail * float(weights[w])) for w in range(n_scen))
            add_constr(terms, 0.0, np.inf)
            for w in range(n_scen):
                add_constr([(eta_idx[iid, w], 1.0), (d_idx[iid, w], -1.0), (zbuf_idx[iid], 1.0)], 0.0, np.inf)
        else:
            for w in range(n_scen):
                mw = float(pool.big_m_mat[w, i_idx])
                add_constr([(dhat_idx[iid], 1.0), (d_idx[iid, w], -1.0), (z_idx[w], mw)], 0.0, np.inf)

    for fid in ctx.active_mto_ids:
        plan = ctx.dataset.fg_plans[fid]
        alpha_k = plan.target_confidence_alpha if plan.target_confidence_alpha is not None else (
            default_alpha_c if plan.business_track == "CUSTOM_HIGH_REL" else default_alpha_b
        )
        if risk_mode == "CVAR":
            inv_tail = 1.0 / max(1e-6, 1.0 - alpha_k)
            terms = [(zmto_idx[fid], 1.0), (slate_idx[fid], -1.0)]
            terms.extend((ximto_idx[fid, w], inv_tail * float(weights[w])) for w in range(n_scen))
            add_constr(terms, -np.inf, plan.ctt_days)
            for w in range(n_scen):
                add_constr([(ximto_idx[fid, w], 1.0), (u_idx[fid, w], -1.0), (zmto_idx[fid], 1.0)], 0.0, np.inf)
        else:
            f_idx = idx_of[fid]
            for w in range(n_scen):
                mw = float(pool.big_m_mat[w, f_idx])
                add_constr([(u_idx[fid, w], 1.0), (slate_idx[fid], -1.0), (z_idx[w], -mw)], -np.inf, plan.ctt_days)

    for rid, (cap_lt, feed_cids) in ctx.drum_feeding_caps.items():
        if risk_mode == "CVAR":
            inv_tail = 1.0 / max(1e-6, 1.0 - default_alpha_b)
            for cid in feed_cids:
                terms = [(zfeed_idx[rid, cid], 1.0), (sdrum_idx[rid], -1.0)]
                terms.extend((psifeed_idx[rid, cid, w], inv_tail * float(weights[w])) for w in range(n_scen))
                add_constr(terms, -np.inf, cap_lt)
                for w in range(n_scen):
                    add_constr([(psifeed_idx[rid, cid, w], 1.0), (u_idx[cid, w], -1.0), (zfeed_idx[rid, cid], 1.0)], 0.0, np.inf)
        else:
            for cid in feed_cids:
                c_idx = idx_of[cid]
                for w in range(n_scen):
                    mw = float(pool.big_m_mat[w, c_idx])
                    add_constr([(u_idx[cid, w], 1.0), (sdrum_idx[rid], -1.0), (z_idx[w], -mw)], -np.inf, cap_lt)

    for iid in ctx.v_flow:
        node = ctx.nodes[iid]
        if ltf_mode == "SOS2_PIECEWISE" and node.spec.ltf_override is None:
            pts = node.ltf_breakpoints
            th = sos_theta_idx[iid]
            yb = sos_bin_idx[iid]
            b_cnt = len(pts)
            add_constr([(th[b], 1.0) for b in range(b_cnt)] + [(x_idx[iid], -1.0)], 0.0, 0.0)
            add_constr([(yb[b], 1.0) for b in range(b_cnt - 1)] + [(x_idx[iid], -1.0)], 0.0, 0.0)
            add_constr([(dhat_idx[iid], 1.0)] + [(th[b], -pts[b][0]) for b in range(b_cnt)], 0.0, 0.0)
            add_constr([(w_idx[iid], 1.0)] + [(th[b], -pts[b][1]) for b in range(b_cnt)], 0.0, 0.0)
            # 显式相邻区间逻辑：theta_0 <= y_0, theta_b <= y_{b-1} + y_b, theta_B <= y_{B-1}
            add_constr([(th[0], 1.0), (yb[0], -1.0)], -np.inf, 0.0)
            for b in range(1, b_cnt - 1):
                add_constr([(th[b], 1.0), (yb[b - 1], -1.0), (yb[b], -1.0)], -np.inf, 0.0)
            add_constr([(th[b_cnt - 1], 1.0), (yb[b_cnt - 2], -1.0)], -np.inf, 0.0)
        else:
            add_constr([(w_idx[iid], 1.0), (dhat_idx[iid], -node.ltf)], 0.0, 0.0)

        add_constr([(rz_idx[iid], 1.0), (w_idx[iid], -node.fdu * (1.0 + node.vf))], 0.0, np.inf)
        gz_floor = max(node.net_moq, node.fdu * node.spec.order_cycle_days)
        add_constr([(gz_idx[iid], 1.0), (x_idx[iid], -gz_floor)], 0.0, np.inf)
        add_constr([(gz_idx[iid], 1.0), (w_idx[iid], -node.fdu)], 0.0, np.inf)
        if node.q_wave_spike > 0:
            add_constr([(rz_idx[iid], 1.0), (dhat_idx[iid], node.fdu), (gz_idx[iid], 1.0), (x_idx[iid], -node.q_wave_spike)], 0.0, np.inf)

        add_constr([(aoh_idx[iid], 1.0), (rz_idx[iid], -1.0), (gz_idx[iid], -0.5)], 0.0, 0.0)
        add_constr([(peak_idx[iid], 1.0), (rz_idx[iid], -1.0), (gz_idx[iid], -1.0)], 0.0, 0.0)

    for iid in ctx.v_res:
        node = ctx.nodes[iid]
        add_constr([(qres_idx[iid], 1.0), (x_idx[iid], -float(node.q_res_min))], 0.0, np.inf)
        add_constr([(qres_idx[iid], 1.0), (dhat_idx[iid], -node.wave_daily_rate)], 0.0, np.inf)
        add_constr([(qres_idx[iid], 1.0), (x_idx[iid], -float(node.q_res_max))], -np.inf, 0.0)
        add_constr([(aoh_idx[iid], 1.0), (qres_idx[iid], -1.0)], 0.0, 0.0)
        add_constr([(peak_idx[iid], 1.0), (qres_idx[iid], -1.0)], 0.0, 0.0)

    for iid in ctx.v_elig:
        node = ctx.nodes[iid]
        if node.retest_yr_per_unit > 0:
            add_constr([(eret_idx[iid], 1.0), (aoh_idx[iid], -1.0), (x_idx[iid], node.retest_free_qty)], 0.0, np.inf)
        if node.usable_shelf_life_days is not None:
            add_constr([(peak_idx[iid], 1.0), (x_idx[iid], -node.fdu * node.usable_shelf_life_days), (ssl_idx[iid], -1.0)], -np.inf, 0.0)

    for zid, zone in ctx.dataset.warehouse_zones.items():
        terms = []
        for iid in ctx.v_elig:
            node = ctx.nodes[iid]
            if node.spec.warehouse_zone_id != zid or node.spec.unit_storage_cap <= 0:
                continue
            cu = node.spec.unit_storage_cap
            if zone.sizing_basis == "TOG" and node.regime == "FLOW_FDU":
                terms.extend([(rz_idx[iid], cu), (dhat_idx[iid], cu * node.fdu), (gz_idx[iid], cu)])
            elif zone.sizing_basis == "AOH":
                terms.append((aoh_idx[iid], cu))
            else:
                terms.append((peak_idx[iid], cu))
        if terms:
            terms.append((scap_idx[zid], -1.0))
            add_constr(terms, -np.inf, zone.effective_capacity)

    n_vars = len(col_names)
    n_cons = len(con_lb)
    A = csc_matrix((vals, (rows_idx, cols_idx)), shape=(n_cons, n_vars))

    if backend == "cplex":
        import cplex

        prob = cplex.Cplex()
        prob.set_results_stream(None)
        prob.set_log_stream(None)
        prob.set_warning_stream(None)
        prob.parameters.timelimit.set(time_limit_sec)
        prob.parameters.mip.tolerances.mipgap.set(mip_gap)

        cpx_ub = [cplex.infinity if np.isinf(u_v) else float(u_v) for u_v in ub]
        cpx_lb = [-cplex.infinity if np.isinf(l_v) else float(l_v) for l_v in lb]
        prob.variables.add(obj=obj, lb=cpx_lb, ub=cpx_ub, types="".join(vtype), names=col_names)

        # 按行构造 CPLEX 稀疏约束
        csr = A.tocsr()
        lin_exprs = []
        senses = []
        rhs = []
        for r in range(n_cons):
            s_i, e_i = csr.indptr[r], csr.indptr[r + 1]
            c_idx = csr.indices[s_i:e_i].tolist()
            c_val = csr.data[s_i:e_i].tolist()
            lo_r, hi_r = con_lb[r], con_ub[r]
            if np.isfinite(lo_r) and np.isfinite(hi_r) and abs(lo_r - hi_r) < 1e-12:
                lin_exprs.append([c_idx, c_val])
                senses.append("E")
                rhs.append(float(lo_r))
            elif np.isfinite(lo_r) and not np.isfinite(hi_r):
                lin_exprs.append([c_idx, c_val])
                senses.append("G")
                rhs.append(float(lo_r))
            elif np.isfinite(hi_r) and not np.isfinite(lo_r):
                lin_exprs.append([c_idx, c_val])
                senses.append("L")
                rhs.append(float(hi_r))
            else:
                lin_exprs.append([c_idx, c_val])
                senses.append("G")
                rhs.append(float(lo_r))
                lin_exprs.append([c_idx, c_val])
                senses.append("L")
                rhs.append(float(hi_r))
        prob.linear_constraints.add(lin_expr=lin_exprs, senses="".join(senses), rhs=rhs)
        prob.solve()
        sol_vec = np.array(prob.solution.get_values(), dtype=float)
        obj_val = float(prob.solution.get_objective_value())
        status_str = prob.solution.get_status_string()
        solver_lbl = "CPLEX"
    else:
        integrality = np.array([1 if vt in ("B", "I") else 0 for vt in vtype], dtype=int)
        res = milp(
            c=np.array(obj, dtype=float),
            integrality=integrality,
            bounds=Bounds(np.array(lb, dtype=float), np.array(ub, dtype=float)),
            constraints=LinearConstraint(A, np.array(con_lb, dtype=float), np.array(con_ub, dtype=float)),
            options={"time_limit": time_limit_sec, "mip_rel_gap": mip_gap},
        )
        if not res.success:
            raise RuntimeError(f"HiGHS 求解失败: {res.message}")
        sol_vec = res.x
        obj_val = float(res.fun)
        status_str = "OPTIMAL"
        solver_lbl = "HiGHS"

    elapsed = time.perf_counter() - t0
    x_vec = np.array([int(round(sol_vec[x_idx[iid]])) for iid in item_ids], dtype=int)
    u_sol = np.array([[sol_vec[u_idx[iid, w]] for iid in item_ids] for w in range(n_scen)], dtype=float)

    sol_items: dict[str, BufferSolutionItem] = {}
    tot_hold = 0.0
    tot_retest = 0.0
    tot_dpa = 0.0
    tot_lam = 0.0
    tot_cash = 0.0

    for i, iid in enumerate(item_ids):
        node = ctx.nodes[iid]
        xi = int(x_vec[i])
        if node.regime == "ZERO_STOCK_ETO":
            sol_items[iid] = BufferSolutionItem(
                item_id=iid, item_name=node.spec.item_name, regime=node.regime, x=0,
                d_hat_days=0.0, w_eff_days=0.0, rz_qty=0.0, yz_qty=0.0, gz_qty=0.0,
                tor_qty=0.0, toy_qty=0.0, tog_qty=0.0, aoh_qty=0.0, peak_oh_qty=0.0,
                q_res_qty=0, retest_excess_qty=0.0, cash_aoh_yuan=0.0,
                annual_holding_yuan=0.0, annual_retest_yuan=0.0, annual_dpa_delta_yuan=0.0,
                annual_lambda_yuan=0.0, shelf_life_slack_qty=0.0, shelf_life_coverage_days=0.0,
            )
            continue

        dh = float(sol_vec[dhat_idx[iid]])
        aoh_v = float(sol_vec[aoh_idx[iid]])
        peak_v = float(sol_vec[peak_idx[iid]])
        eret_v = float(sol_vec[eret_idx[iid]]) if iid in eret_idx else 0.0
        ssl_v = float(sol_vec[ssl_idx[iid]]) if iid in ssl_idx else 0.0

        if node.regime == "FLOW_FDU":
            wv = float(sol_vec[w_idx[iid]])
            rz_v = float(sol_vec[rz_idx[iid]])
            gz_v = float(sol_vec[gz_idx[iid]])
            yz_v = node.fdu * dh
            qr_v = 0
        else:
            wv = dh
            rz_v = float(sol_vec[qres_idx[iid]])
            gz_v = 0.0
            yz_v = 0.0
            qr_v = int(round(sol_vec[qres_idx[iid]]))

        cash_v = aoh_v * node.direct_material_cost
        hold_v = aoh_v * node.h_base_yr
        ret_v = eret_v * node.retest_yr_per_unit
        dpa_v = node.dpa_delta_yr * xi
        lam_v = (node.lambda_yr * lambda_scale) * xi

        tot_cash += cash_v
        tot_hold += hold_v
        tot_retest += ret_v
        tot_dpa += dpa_v
        tot_lam += lam_v

        sl_cov = (peak_v / node.fdu) if node.fdu > 1e-12 else 0.0
        sol_items[iid] = BufferSolutionItem(
            item_id=iid, item_name=node.spec.item_name, regime=node.regime, x=xi,
            d_hat_days=dh, w_eff_days=wv, rz_qty=rz_v, yz_qty=yz_v, gz_qty=gz_v,
            tor_qty=rz_v, toy_qty=rz_v + yz_v, tog_qty=rz_v + yz_v + gz_v,
            aoh_qty=aoh_v, peak_oh_qty=peak_v, q_res_qty=qr_v, retest_excess_qty=eret_v,
            cash_aoh_yuan=cash_v, annual_holding_yuan=hold_v, annual_retest_yuan=ret_v,
            annual_dpa_delta_yuan=dpa_v, annual_lambda_yuan=lam_v,
            shelf_life_slack_qty=ssl_v, shelf_life_coverage_days=sl_cov,
        )

    zone_used = {}
    zone_cap = {}
    zone_ov = {}
    tot_ov = 0.0
    for zid, zone in ctx.dataset.warehouse_zones.items():
        used = 0.0
        for iid in ctx.v_elig:
            node = ctx.nodes[iid]
            if node.spec.warehouse_zone_id == zid:
                si = sol_items[iid]
                if zone.sizing_basis == "TOG" and node.regime == "FLOW_FDU":
                    basis_qty = si.tog_qty
                elif zone.sizing_basis == "AOH":
                    basis_qty = si.aoh_qty
                else:
                    basis_qty = si.peak_oh_qty
                used += node.spec.unit_storage_cap * basis_qty
        ov = float(sol_vec[scap_idx[zid]])
        zone_used[zid] = used
        zone_cap[zid] = zone.effective_capacity
        zone_ov[zid] = ov
        tot_ov += ov * zone.overflow_annual_cost_per_unit

    mto_late = {fid: float(sol_vec[slate_idx[fid]]) for fid in ctx.active_mto_ids}
    mto_cvar = {}
    tot_late_pen = 0.0
    for fid in ctx.active_mto_ids:
        plan = ctx.dataset.fg_plans[fid]
        alpha_k = plan.target_confidence_alpha if plan.target_confidence_alpha is not None else (
            default_alpha_c if plan.business_track == "CUSTOM_HIGH_REL" else default_alpha_b
        )
        mto_cvar[fid] = weighted_cvar(u_sol[:, idx_of[fid]], weights, alpha_k)
        pen = plan.late_penalty_per_day if plan.late_penalty_per_day is not None else late_pen_def
        tot_late_pen += pen * mto_late[fid]

    tot_sl_pen = sum(sl_pen_def * float(sol_vec[ssl_idx[iid]]) for iid in ssl_idx)
    drum_ov = {rid: float(sol_vec[sdrum_idx[rid]]) for rid in sdrum_idx}
    tot_drum_pen = sum(drum_pen_def * v for v in drum_ov.values())

    return OptimizationResult(
        scenario_name=ctx.scenario_name,
        solver_used=solver_lbl,
        solve_status=status_str,
        solve_time_sec=elapsed,
        cutting_plane_rounds=0,
        objective_annual_yuan=obj_val,
        annual_holding_yuan=tot_hold,
        annual_retest_yuan=tot_retest,
        annual_dpa_delta_yuan=tot_dpa,
        annual_lambda_yuan=tot_lam,
        annual_overflow_yuan=tot_ov,
        annual_late_penalty_yuan=tot_late_pen,
        annual_sl_penalty_yuan=tot_sl_pen,
        annual_drum_penalty_yuan=tot_drum_pen,
        total_aoh_cash_yuan=tot_cash,
        total_buffers_count=int(sum(x_vec)),
        x_vec=x_vec,
        items=sol_items,
        mto_late_days=mto_late,
        mto_cvar_lt_days=mto_cvar,
        zone_peak_used=zone_used,
        zone_effective_cap=zone_cap,
        zone_overflow=zone_ov,
        drum_feeding_overflow=drum_ov,
        warnings=list(ctx.warnings) + list(pool.warnings),
    )


def solve_single_pool(
    ctx: ScenarioContext,
    pool: ScenarioPool,
    solver: str = "gurobi",
    k_max_override: Optional[int] = None,
    lambda_scale: float = 1.0,
    time_limit_sec: float = 120.0,
    mip_gap: float = 1e-4,
) -> OptimizationResult:
    """在指定场景池上调用首选求解器求解 Hybrid SMILP。"""
    backend = resolve_solver_backend(solver)
    if backend == "gurobi":
        return _solve_single_pool_gurobi(ctx, pool, k_max_override, lambda_scale, time_limit_sec, mip_gap)
    return _solve_single_pool_matrix_milp(ctx, pool, backend, k_max_override, lambda_scale, time_limit_sec, mip_gap)


def solve_with_cutting_plane(
    ctx: ScenarioContext,
    full_pool: ScenarioPool,
    solver: str = "gurobi",
    initial_strata: int = 35,
    max_rounds: int = 4,
    refine_top_strata: int = 3,
    cvar_tol_days: float = 0.50,
    k_max_override: Optional[int] = None,
    lambda_scale: float = 1.0,
    time_limit_sec: float = 120.0,
) -> OptimizationResult:
    """两阶段场景筛选 + 自适应分层切平面加速求解器。"""
    t0 = time.perf_counter()
    n_full = full_pool.t_mat.shape[0]
    if n_full <= initial_strata:
        res = solve_single_pool(ctx, full_pool, solver=solver, k_max_override=k_max_override, lambda_scale=lambda_scale, time_limit_sec=time_limit_sec)
        res.cutting_plane_rounds = 1
        return res

    _, strata_members = build_stratified_subpool(full_pool, n_strata=initial_strata)
    # 维护每个分层是否已展开（未展开用中位数代表整层权重；已展开则纳入全部层内真实场景）
    expanded: set[int] = set()
    idx_of = {iid: i for i, iid in enumerate(ctx.active_item_ids)}
    policy = ctx.dataset.policy
    default_alpha_b = float(policy["default_alpha_batch"])
    default_alpha_c = float(policy["default_alpha_custom"])

    def build_active_pool() -> ScenarioPool:
        sel_idx: list[int] = []
        sel_w: list[float] = []
        for s_id, members in enumerate(strata_members):
            if s_id in expanded:
                for m_idx in members:
                    sel_idx.append(int(m_idx))
                    sel_w.append(float(full_pool.weights[m_idx]))
            else:
                rep = int(members[len(members) // 2])
                sel_idx.append(rep)
                sel_w.append(float(np.sum(full_pool.weights[members])))
        arr = np.array(sel_idx, dtype=int)
        w_arr = np.array(sel_w, dtype=float)
        w_arr /= np.sum(w_arr)
        return ScenarioPool(
            item_ids=full_pool.item_ids,
            weights=w_arr,
            t_mat=full_pool.t_mat[arr],
            t_base_no_queue=full_pool.t_base_no_queue[arr],
            queue_wait_draws={k: v[arr] for k, v in full_pool.queue_wait_draws.items()},
            big_m_mat=full_pool.big_m_mat[arr],
            big_m_bar=full_pool.big_m_bar,
            drum_stats=full_pool.drum_stats,
            warnings=list(full_pool.warnings),
        )

    best_res: Optional[OptimizationResult] = None
    rounds_done = 0
    for r_idx in range(1, max_rounds + 1):
        rounds_done = r_idx
        active_pool = build_active_pool()
        res = solve_single_pool(
            ctx, active_pool, solver=solver, k_max_override=k_max_override, lambda_scale=lambda_scale, time_limit_sec=time_limit_sec
        )
        best_res = res

        # 固定 x^* 在完整场景池执行毫秒级前向 DAG 扫描
        u_full, d_full = evaluate_dag_vectorized(ctx, full_pool, res.x_vec)
        risk_mode = policy.get("risk_measure_mode", "CVAR").upper()

        def tail_stat(vals: np.ndarray, wts: np.ndarray, alp: float) -> float:
            if risk_mode == "EXACT_VAR":
                # 离散加权 alpha 分位数
                ord_idx = np.argsort(vals)
                sv, sw = vals[ord_idx], wts[ord_idx]
                cdf = np.cumsum(sw)
                pos = int(np.searchsorted(cdf, alp - 1e-12))
                return float(sv[min(pos, len(sv) - 1)])
            return weighted_cvar(vals, wts, alp)

        # 计算每个未展开分层在“MTO 违约”与“假解耦超调”上的尾部超限贡献度
        stratum_scores = np.zeros(len(strata_members), dtype=float)
        max_gap = 0.0

        for fid in ctx.active_mto_ids:
            f_col = idx_of[fid]
            plan = ctx.dataset.fg_plans[fid]
            alpha_k = plan.target_confidence_alpha if plan.target_confidence_alpha is not None else (
                default_alpha_c if plan.business_track == "CUSTOM_HIGH_REL" else default_alpha_b
            )
            cvar_true = tail_stat(u_full[:, f_col], full_pool.weights, alpha_k)
            allowed = plan.ctt_days + res.mto_late_days[fid]
            gap = max(0.0, cvar_true - allowed)
            max_gap = max(max_gap, gap)
            if gap > cvar_tol_days:
                exc = np.maximum(0.0, u_full[:, f_col] - allowed)
                for s_id, members in enumerate(strata_members):
                    if s_id not in expanded:
                        stratum_scores[s_id] += float(np.sum(full_pool.weights[members] * exc[members]))

        for iid in ctx.v_elig:
            if res.items[iid].x == 0:
                continue
            i_col = idx_of[iid]
            node = ctx.nodes[iid]
            alpha_i = default_alpha_c if node.spec.business_track == "CUSTOM_HIGH_REL" else default_alpha_b
            cvar_true = tail_stat(d_full[:, i_col], full_pool.weights, alpha_i)
            gap = max(0.0, cvar_true - res.items[iid].d_hat_days)
            max_gap = max(max_gap, gap)
            if gap > cvar_tol_days:
                exc = np.maximum(0.0, d_full[:, i_col] - res.items[iid].d_hat_days)
                for s_id, members in enumerate(strata_members):
                    if s_id not in expanded:
                        stratum_scores[s_id] += float(np.sum(full_pool.weights[members] * exc[members]))

        if max_gap <= cvar_tol_days or len(expanded) == len(strata_members):
            break

        # 展开最具破坏性的 Top-K 未展开分层
        candidates = [s_id for s_id in np.argsort(stratum_scores)[::-1] if s_id not in expanded and stratum_scores[s_id] > 0]
        if not candidates:
            break
        for s_id in candidates[:refine_top_strata]:
            expanded.add(int(s_id))

    assert best_res is not None
    best_res.cutting_plane_rounds = rounds_done
    best_res.solve_time_sec = time.perf_counter() - t0
    return best_res


def _subset_context_for_component(ctx: ScenarioContext, comp_ids: set[str]) -> ScenarioContext:
    """构造单连通 BOM 分量的独立子上下文。"""
    sub_topo = [iid for iid in ctx.active_item_ids if iid in comp_ids]
    sub_rev = [iid for iid in ctx.active_rev_topo if iid in comp_ids]
    sub_fg = [fid for fid in ctx.active_fg_ids if fid in comp_ids]
    sub_mts = [fid for fid in ctx.active_mts_ids if fid in comp_ids]
    sub_mto = [fid for fid in ctx.active_mto_ids if fid in comp_ids]
    sub_edges = [e for e in ctx.active_edges if e.parent_item_id in comp_ids and e.child_item_id in comp_ids]
    sub_ch = {iid: [e for e in ctx.children_map[iid] if e.child_item_id in comp_ids] for iid in sub_topo}
    sub_pa = {iid: [e for e in ctx.parents_map[iid] if e.parent_item_id in comp_ids] for iid in sub_topo}
    sub_nodes = {iid: ctx.nodes[iid] for iid in sub_topo}
    sub_flow = [iid for iid in ctx.v_flow if iid in comp_ids]
    sub_res = [iid for iid in ctx.v_res if iid in comp_ids]
    sub_eto = [iid for iid in ctx.v_eto if iid in comp_ids]
    sub_elig = [iid for iid in ctx.v_elig if iid in comp_ids]
    sub_crit = [iid for iid in ctx.v_crit if iid in comp_ids]
    sub_drum_caps = {
        rid: (cap, [cid for cid in cids if cid in comp_ids])
        for rid, (cap, cids) in ctx.drum_feeding_caps.items()
        if any(cid in comp_ids for cid in cids)
    }
    return ScenarioContext(
        scenario_name=ctx.scenario_name,
        dataset=ctx.dataset,
        active_item_ids=sub_topo,
        active_rev_topo=sub_rev,
        active_fg_ids=sub_fg,
        active_mts_ids=sub_mts,
        active_mto_ids=sub_mto,
        active_edges=sub_edges,
        children_map=sub_ch,
        parents_map=sub_pa,
        active_missions=[m for m in ctx.active_missions if m.item_id in comp_ids],
        nodes=sub_nodes,
        phi={iid: ctx.phi[iid] for iid in sub_topo},
        v_flow=sub_flow,
        v_res=sub_res,
        v_eto=sub_eto,
        v_elig=sub_elig,
        v_crit=sub_crit,
        drum_feeding_caps=sub_drum_caps,
        components=[sub_topo],
        can_decompose_components=False,
        active_revenue_wan=ctx.active_revenue_wan,
        active_gross_margin_wan=ctx.active_gross_margin_wan,
        warnings=[],
    )


def solve_scenario(
    ctx: ScenarioContext,
    full_pool: ScenarioPool,
    solver: str = "gurobi",
    k_max_override: Optional[int] = None,
    lambda_scale: float = 1.0,
    time_limit_sec: float = 120.0,
) -> OptimizationResult:
    """统一求解入口：当无跨分量耦合约束时自动拆解连通分量并合并求解，大网自动走两阶段切平面迭代。"""
    if (not ctx.can_decompose_components) or len(ctx.components) <= 1 or k_max_override is not None:
        return solve_with_cutting_plane(
            ctx,
            full_pool,
            solver=solver,
            k_max_override=k_max_override,
            lambda_scale=lambda_scale,
            time_limit_sec=time_limit_sec,
        )

    t0 = time.perf_counter()
    idx_of = {iid: i for i, iid in enumerate(full_pool.item_ids)}
    merged_items: dict[str, BufferSolutionItem] = {}
    merged_mto_late: dict[str, float] = {}
    merged_mto_cvar: dict[str, float] = {}
    merged_zone_used = {zid: 0.0 for zid in ctx.dataset.warehouse_zones}
    merged_zone_cap = {zid: z.effective_capacity for zid, z in ctx.dataset.warehouse_zones.items()}
    merged_zone_ov = {zid: 0.0 for zid in ctx.dataset.warehouse_zones}
    merged_drum_ov: dict[str, float] = {}

    tot_obj = 0.0
    tot_hold = 0.0
    tot_retest = 0.0
    tot_dpa = 0.0
    tot_lam = 0.0
    tot_ov = 0.0
    tot_late_pen = 0.0
    tot_sl_pen = 0.0
    tot_drum_pen = 0.0
    tot_cash = 0.0
    max_rounds = 1
    solver_used = solver

    for comp in ctx.components:
        comp_set = set(comp)
        sub_ctx = _subset_context_for_component(ctx, comp_set)
        cols = np.array([idx_of[iid] for iid in sub_ctx.active_item_ids], dtype=int)
        sub_pool = ScenarioPool(
            item_ids=sub_ctx.active_item_ids,
            weights=full_pool.weights,
            t_mat=full_pool.t_mat[:, cols],
            t_base_no_queue=full_pool.t_base_no_queue[:, cols],
            queue_wait_draws=full_pool.queue_wait_draws,
            big_m_mat=full_pool.big_m_mat[:, cols],
            big_m_bar=full_pool.big_m_bar[cols],
            drum_stats=full_pool.drum_stats,
            warnings=[],
        )
        sub_res = solve_with_cutting_plane(sub_ctx, sub_pool, solver=solver, lambda_scale=lambda_scale, time_limit_sec=time_limit_sec)
        solver_used = sub_res.solver_used
        max_rounds = max(max_rounds, sub_res.cutting_plane_rounds)
        tot_obj += sub_res.objective_annual_yuan
        tot_hold += sub_res.annual_holding_yuan
        tot_retest += sub_res.annual_retest_yuan
        tot_dpa += sub_res.annual_dpa_delta_yuan
        tot_lam += sub_res.annual_lambda_yuan
        tot_ov += sub_res.annual_overflow_yuan
        tot_late_pen += sub_res.annual_late_penalty_yuan
        tot_sl_pen += sub_res.annual_sl_penalty_yuan
        tot_drum_pen += sub_res.annual_drum_penalty_yuan
        tot_cash += sub_res.total_aoh_cash_yuan
        merged_items.update(sub_res.items)
        merged_mto_late.update(sub_res.mto_late_days)
        merged_mto_cvar.update(sub_res.mto_cvar_lt_days)
        for zid in merged_zone_used:
            merged_zone_used[zid] += sub_res.zone_peak_used.get(zid, 0.0)
            merged_zone_ov[zid] += sub_res.zone_overflow.get(zid, 0.0)
        for rid, val in sub_res.drum_feeding_overflow.items():
            merged_drum_ov[rid] = max(merged_drum_ov.get(rid, 0.0), val)

    x_vec = np.array([merged_items[iid].x for iid in ctx.active_item_ids], dtype=int)
    return OptimizationResult(
        scenario_name=ctx.scenario_name,
        solver_used=solver_used,
        solve_status="OPTIMAL",
        solve_time_sec=time.perf_counter() - t0,
        cutting_plane_rounds=max_rounds,
        objective_annual_yuan=tot_obj,
        annual_holding_yuan=tot_hold,
        annual_retest_yuan=tot_retest,
        annual_dpa_delta_yuan=tot_dpa,
        annual_lambda_yuan=tot_lam,
        annual_overflow_yuan=tot_ov,
        annual_late_penalty_yuan=tot_late_pen,
        annual_sl_penalty_yuan=tot_sl_pen,
        annual_drum_penalty_yuan=tot_drum_pen,
        total_aoh_cash_yuan=tot_cash,
        total_buffers_count=int(sum(x_vec)),
        x_vec=x_vec,
        items=merged_items,
        mto_late_days=merged_mto_late,
        mto_cvar_lt_days=merged_mto_cvar,
        zone_peak_used=merged_zone_used,
        zone_effective_cap=merged_zone_cap,
        zone_overflow=merged_zone_ov,
        drum_feeding_overflow=merged_drum_ov,
        warnings=list(ctx.warnings) + list(full_pool.warnings),
    )
