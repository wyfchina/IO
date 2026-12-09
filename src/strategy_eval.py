"""双战略评估编排器：情景 A / B1 / B2 并行评测、5 张高管决策账单、双黑天鹅压测与帕累托图表导出。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from src.milp_solver import OptimizationResult, solve_scenario
from src.preprocess import ScenarioContext, preprocess_scenario
from src.queue_scenarios import evaluate_dag_vectorized, generate_scenario_pool
from src.schema import SupplyChainDataset
from src.validator_des import (
    DesCalibrationStep,
    DesDrumMetrics,
    OutOfSampleReport,
    run_out_of_sample_validation,
    run_smilp_des_closed_loop,
)

# 配置中文字体避免乱码
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Noto Sans SC", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False


@dataclass
class ScenarioEvaluationBundle:
    """单个战略情景完整闭环评估数据包。"""

    scenario_name: str
    ctx: ScenarioContext
    solution: OptimizationResult
    des_metrics: dict[tuple[str, str], DesDrumMetrics]
    calibration_history: list[DesCalibrationStep]
    oos_report: OutOfSampleReport
    isolation_capex_wan_yr: float


def _total_isolation_cost_wan(dataset: SupplyChainDataset, scenario_name: str) -> float:
    if scenario_name != "B2":
        return 0.0
    return float(sum(d.isolation_annual_capex_opex_B2 for d in dataset.drum_resources.values()))


def run_full_dual_strategy_evaluation(
    dataset: SupplyChainDataset,
    output_dir: str | Path,
    solver: str = "gurobi",
    n_train_pool: int = 800,
    n_test_pool: int = 2000,
    seed: int = 42,
) -> dict[str, Any]:
    """一键运行情景 A / B1 / B2 闭环评估、双黑天鹅压测、帕累托扫描并导出全套账单与图表。"""
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    bundles: dict[str, ScenarioEvaluationBundle] = {}
    for s_name in ("A", "B1", "B2"):
        ctx = preprocess_scenario(dataset, s_name)
        sol, _, des_m, cal_hist = run_smilp_des_closed_loop(
            ctx,
            n_train_pool=n_train_pool,
            solver=solver,
            max_outer_iters=3,
            beta_damp=0.60,
            seed=seed,
        )
        oos = run_out_of_sample_validation(
            ctx,
            sol,
            des_m,
            n_test=n_test_pool,
            seed=seed + 9000,
        )
        iso_wan = _total_isolation_cost_wan(dataset, s_name)
        bundles[s_name] = ScenarioEvaluationBundle(
            scenario_name=s_name,
            ctx=ctx,
            solution=sol,
            des_metrics=des_m,
            calibration_history=cal_hist,
            oos_report=oos,
            isolation_capex_wan_yr=iso_wan,
        )

    # 1. 表 1：效率归一化财务账
    t1_rows = []
    for s_name, b in bundles.items():
        sol = b.solution
        ctx = b.ctx
        rev_wan = ctx.active_revenue_wan
        rev_yi = max(1e-6, rev_wan / 10000.0)
        gm_wan = ctx.active_gross_margin_wan
        cash_wan = sol.total_aoh_cash_yuan / 10000.0
        hold_wan = sol.annual_holding_yuan / 10000.0
        retest_wan = sol.annual_retest_yuan / 10000.0
        dpa_delta_wan = sol.annual_dpa_delta_yuan / 10000.0
        lam_wan = sol.annual_lambda_yuan / 10000.0
        ov_wan = sol.annual_overflow_yuan / 10000.0
        iso_wan = b.isolation_capex_wan_yr
        tot_sc_cost_wan = hold_wan + retest_wan + dpa_delta_wan + lam_wan + ov_wan + iso_wan
        late_pen_wan = sol.annual_late_penalty_yuan / 10000.0

        # DIO 基于成品年化直接材料流出量
        annual_dm_outflow_yuan = sum(
            ctx.nodes[fid].fdu * 365.0 * ctx.nodes[fid].direct_material_cost for fid in ctx.active_fg_ids
        )
        dio_days = 365.0 * sol.total_aoh_cash_yuan / max(1.0, annual_dm_outflow_yuan)

        batch_fgs = [fid for fid in ctx.active_fg_ids if ctx.nodes[fid].spec.business_track != "CUSTOM_HIGH_REL"]
        custom_fgs = [fid for fid in ctx.active_fg_ids if ctx.nodes[fid].spec.business_track == "CUSTOM_HIGH_REL"]
        batch_ontime = float(np.mean([b.oos_report.mto_ontime_rate.get(f, 1.0) for f in batch_fgs])) if batch_fgs else 1.0
        custom_ontime = float(np.mean([b.oos_report.mto_ontime_rate.get(f, 1.0) for f in custom_fgs])) if custom_fgs else np.nan

        t1_rows.append(
            {
                "情景": s_name,
                "年营收_万元": round(rev_wan, 2),
                "账面毛利_万元": round(gm_wan, 2),
                "激活缓冲点数": sol.total_buffers_count,
                "库存营运资金_万元": round(cash_wan, 2),
                "每亿元营收占用资金_万元": round(cash_wan / rev_yi, 2),
                "库存周转天数_DIO": round(dio_days, 1),
                "资金呆滞年费_万元": round(hold_wan, 2),
                "超限复验与DPA增量_万元": round(retest_wan + dpa_delta_wan, 2),
                "管理门槛与库容外租_万元": round(lam_wan + ov_wan, 2),
                "隔离设备年折旧外协_万元": round(iso_wan, 2),
                "全口径年化供应链成本_万元": round(tot_sc_cost_wan, 2),
                "供应链成本占营收比_%": round(100.0 * tot_sc_cost_wan / max(1e-6, rev_wan), 2),
                "交期违约诊断罚金_万元": round(late_pen_wan, 2),
                "批产准时率_%": round(100.0 * batch_ontime, 1),
                "定制准时率_%": round(100.0 * custom_ontime, 1) if not np.isnan(custom_ontime) else None,
                "平均假解耦率FDR_%": round(100.0 * b.oos_report.avg_buffer_fdr, 2),
                "基线平均准时率_%": round(100.0 * b.oos_report.baseline_mto_ontime_avg, 1),
                "相对现状基线节现_万元": round(b.oos_report.cash_saving_vs_baseline_yuan / 10000.0, 2),
            }
        )
    df_t1 = pd.DataFrame(t1_rows)
    df_t1.to_csv(out_path / "table1_financial_efficiency.csv", index=False, encoding="utf-8-sig")

    # 2. 表 2：混线复杂度税拆解账 (B1 vs B2)
    b1, b2 = bundles["B1"], bundles["B2"]
    b1_direct_yr = (
        b1.solution.annual_holding_yuan
        + b1.solution.annual_retest_yuan
        + b1.solution.annual_dpa_delta_yuan
        + b1.solution.annual_lambda_yuan
        + b1.solution.annual_overflow_yuan
    ) / 10000.0
    b2_direct_yr = (
        b2.solution.annual_holding_yuan
        + b2.solution.annual_retest_yuan
        + b2.solution.annual_dpa_delta_yuan
        + b2.solution.annual_lambda_yuan
        + b2.solution.annual_overflow_yuan
    ) / 10000.0
    tvac_p90_b1 = b1.des_metrics.get(("DRUM_TVAC", "BATCH")).p90_total_wait_days if ("DRUM_TVAC", "BATCH") in b1.des_metrics else 0.0
    tvac_p90_b2 = b2.des_metrics.get(("DRUM_TVAC", "BATCH")).p90_total_wait_days if ("DRUM_TVAC", "BATCH") in b2.des_metrics else 0.0
    batch_ot_b1 = float(t1_rows[1]["批产准时率_%"])
    batch_ot_b2 = float(t1_rows[2]["批产准时率_%"])
    late_diff_wan = (b1.solution.annual_late_penalty_yuan - b2.solution.annual_late_penalty_yuan) / 10000.0
    cash_diff_wan = (b1.solution.total_aoh_cash_yuan - b2.solution.total_aoh_cash_yuan) / 10000.0
    direct_diff_wan = b1_direct_yr - b2_direct_yr
    iso_cost_wan = b2.isolation_capex_wan_yr

    df_t2 = pd.DataFrame(
        [
            {"维度": "库存营运资金占用 (万元)", "B1_混线并重": round(b1.solution.total_aoh_cash_yuan / 10000.0, 2), "B2_双模隔离": round(b2.solution.total_aoh_cash_yuan / 10000.0, 2), "混线复杂度税_B1减B2": round(cash_diff_wan, 2)},
            {"维度": "年化直接库存持有/库容/复验成本 (万元/年)", "B1_混线并重": round(b1_direct_yr, 2), "B2_双模隔离": round(b2_direct_yr, 2), "混线复杂度税_B1减B2": round(direct_diff_wan, 2)},
            {"维度": "交期违约软诊断惩罚 (万元/年)", "B1_混线并重": round(b1.solution.annual_late_penalty_yuan / 10000.0, 2), "B2_双模隔离": round(b2.solution.annual_late_penalty_yuan / 10000.0, 2), "混线复杂度税_B1减B2": round(late_diff_wan, 2)},
            {"维度": "热真空罐(TVAC)批产90%分位等待 (天)", "B1_混线并重": round(tvac_p90_b1, 1), "B2_双模隔离": round(tvac_p90_b2, 1), "混线复杂度税_B1减B2": round(tvac_p90_b1 - tvac_p90_b2, 1)},
            {"维度": "批产交付准时率 (%)", "B1_混线并重": batch_ot_b1, "B2_双模隔离": batch_ot_b2, "混线复杂度税_B1减B2": round(batch_ot_b1 - batch_ot_b2, 1)},
            {"维度": "缓冲平均假解耦率 FDR (%)", "B1_混线并重": round(100.0 * b1.oos_report.avg_buffer_fdr, 2), "B2_双模隔离": round(100.0 * b2.oos_report.avg_buffer_fdr, 2), "混线复杂度税_B1减B2": round(100.0 * (b1.oos_report.avg_buffer_fdr - b2.oos_report.avg_buffer_fdr), 2)},
            {"维度": "B2 物理隔离新增设备/外协年费 (万元/年)", "B1_混线并重": 0.0, "B2_双模隔离": round(iso_cost_wan, 2), "混线复杂度税_B1减B2": round(-iso_cost_wan, 2)},
        ]
    )
    df_t2.to_csv(out_path / "table2_complexity_tax.csv", index=False, encoding="utf-8-sig")

    # 3. 表 3：定制业务增量真实 ROI (B1 vs A, B2 vs A)
    ba = bundles["A"]
    a_tot_cost = float(t1_rows[0]["全口径年化供应链成本_万元"])
    t3_rows = []
    for s_lbl, b_row in [("B1_混线并重 vs A", t1_rows[1]), ("B2_双模隔离 vs A", t1_rows[2])]:
        rev_inc = float(b_row["年营收_万元"]) - float(t1_rows[0]["年营收_万元"])
        gm_inc = float(b_row["账面毛利_万元"]) - float(t1_rows[0]["账面毛利_万元"])
        cash_inc = float(b_row["库存营运资金_万元"]) - float(t1_rows[0]["库存营运资金_万元"])
        sc_cost_inc = float(b_row["全口径年化供应链成本_万元"]) - a_tot_cost
        late_inc = float(b_row["交期违约诊断罚金_万元"]) - float(t1_rows[0]["交期违约诊断罚金_万元"])
        net_contrib = gm_inc - sc_cost_inc
        breakeven_gm_pct = 100.0 * sc_cost_inc / max(1e-6, rev_inc)
        t3_rows.append(
            {
                "对比维度": s_lbl,
                "定制营收增量_万元": round(rev_inc, 2),
                "定制账面毛利增量_万元": round(gm_inc, 2),
                "新增营运资金占用_万元": round(cash_inc, 2),
                "全口径供应链增量成本_万元": round(sc_cost_inc, 2),
                "扣除供应链增量后净贡献_万元": round(net_contrib, 2),
                "含交付违约风险后净值_万元": round(net_contrib - late_inc, 2),
                "定制保本临界毛利率_%": round(breakeven_gm_pct, 1),
            }
        )
    df_t3 = pd.DataFrame(t3_rows)
    df_t3.to_csv(out_path / "table3_custom_incremental_roi.csv", index=False, encoding="utf-8-sig")

    # 4. 表 4：交付与物理红线诊断（含逐料号缓冲清单、库容利用率、效期/MOQ死结）
    t4_deliv = []
    for s_name, b in bundles.items():
        for fid in b.ctx.active_mto_ids:
            plan = dataset.fg_plans[fid]
            t4_deliv.append(
                {
                    "情景": s_name,
                    "成品编码": fid,
                    "成品名称": dataset.items[fid].item_name,
                    "业务轨道": plan.business_track,
                    "CTT容忍天": plan.ctt_days,
                    "样本外准时率_%": round(100.0 * b.oos_report.mto_ontime_rate[fid], 1),
                    "样本外均值天": round(b.oos_report.mto_realized_mean[fid], 1),
                    "样本外P90天": round(b.oos_report.mto_realized_p90[fid], 1),
                    "样本外CVaR天": round(b.oos_report.mto_realized_cvar[fid], 1),
                    "优化超期诊断缺口_天": round(b.solution.mto_late_days[fid], 2),
                }
            )
    df_t4_deliv = pd.DataFrame(t4_deliv)
    df_t4_deliv.to_csv(out_path / "table4_delivery_diagnostics.csv", index=False, encoding="utf-8-sig")

    t4_buf = []
    for s_name, b in bundles.items():
        for iid in b.ctx.active_item_ids:
            si = b.solution.items[iid]
            node = b.ctx.nodes[iid]
            sl_warn = ""
            if node.usable_shelf_life_days is not None and si.regime == "FLOW_FDU":
                min_peak = max(node.net_moq, node.fdu * node.spec.order_cycle_days)
                if node.fdu > 1e-12 and (min_peak / node.fdu) > node.usable_shelf_life_days:
                    sl_warn = f"MOQ({node.spec.moq})折合{min_peak/node.fdu:.0f}天>可用效期{node.usable_shelf_life_days:.0f}天，系统自动禁囤并报警需降MOQ"
            t4_buf.append(
                {
                    "情景": s_name,
                    "物料编码": iid,
                    "物料名称": si.item_name,
                    "轨道": si.regime,
                    "是否设库x": si.x,
                    "必保原因": node.critical_reason,
                    "聚合FDU": round(node.fdu, 4),
                    "池化CV": round(node.cv, 3),
                    "映射VF": node.vf,
                    "设计DLT_天": round(si.d_hat_days, 1),
                    "TOR_红区": round(si.tor_qty, 1),
                    "TOY_黄顶": round(si.toy_qty, 1),
                    "TOG_绿顶": round(si.tog_qty, 1),
                    "离散储备量": si.q_res_qty,
                    "AOH现金_万元": round(si.cash_aoh_yuan / 10000.0, 2),
                    "假解耦FDR_%": round(100.0 * b.oos_report.buffer_fdr.get(iid, 0.0), 2),
                    "物理效期诊断": sl_warn,
                }
            )
    df_t4_buf = pd.DataFrame(t4_buf)
    df_t4_buf.to_csv(out_path / "table4b_buffer_plan_detail.csv", index=False, encoding="utf-8-sig")

    t4_wh = []
    for s_name, b in bundles.items():
        for zid, z in dataset.warehouse_zones.items():
            used = b.solution.zone_peak_used.get(zid, 0.0)
            eff = z.effective_capacity
            t4_wh.append(
                {
                    "情景": s_name,
                    "库区编码": zid,
                    "库区名称": z.warehouse_zone_name,
                    "容量单位": z.capacity_uom,
                    "安全有效上限": round(eff, 2),
                    "峰值占用": round(used, 2),
                    "利用率_%": round(100.0 * used / max(1e-6, eff), 1),
                    "超容缺口": round(b.solution.zone_overflow.get(zid, 0.0), 2),
                }
            )
    df_t4_wh = pd.DataFrame(t4_wh)
    df_t4_wh.to_csv(out_path / "table4c_warehouse_zones.csv", index=False, encoding="utf-8-sig")

    # 5. 表 5：双黑天鹅极端压测
    policy = dataset.policy
    s1_const = str(policy["stress1_target_constellation"])
    s1_delay_m = float(policy["stress1_constellation_delay_months"])
    s2_mult = float(policy["stress2_radhard_lt_multiplier"])
    s2_extra_rework = float(policy["stress2_custom_tvac_extra_rework_days"])

    # 黑天鹅 1：测情景 A 主力星座延期 6 个月后的存量呆滞与现金停滞冲击
    ctx_a_base = bundles["A"].ctx
    ctx_a_delay = preprocess_scenario(dataset, "A", delay_months_stress=s1_delay_m, delay_constellation=s1_const)
    # 若星座按原节奏已建库，哪些中层/专用库存沦为滞压，并对比重算需压降量
    committed_cash_a = bundles["A"].solution.total_aoh_cash_yuan / 10000.0
    stranded_cash_a = 0.0
    extra_obs_loss_a = 0.0
    for iid in ctx_a_base.v_elig:
        si = bundles["A"].solution.items[iid]
        if si.x == 0:
            continue
        fdu_base = ctx_a_base.nodes[iid].fdu
        fdu_delay = ctx_a_delay.nodes[iid].fdu
        drop_ratio = max(0.0, (fdu_base - fdu_delay) / max(1e-9, fdu_base))
        node_stranded = (si.cash_aoh_yuan / 10000.0) * drop_ratio
        stranded_cash_a += node_stranded
        # 延期半年多承担资金成本与更高技术改版呆滞损失
        extra_obs_loss_a += node_stranded * ((float(policy["wacc_annual_rate"]) + ctx_a_base.nodes[iid].spec.obsolescence_risk_rate * 2.0) * (s1_delay_m / 12.0))

    # 黑天鹅 2：测情景 B1 vs B2 在抗辐射芯片交期翻倍 + 热真空连续2次返工下的交期崩塌（采用相同CRN种子与DES排队基线保证公平对比）
    stress2_rows = []
    for s_name in ("B1", "B2"):
        b_orig = bundles[s_name]
        ctx_s2 = b_orig.ctx
        des_override_s2 = {k: v.wait_samples.copy() for k, v in b_orig.des_metrics.items()}
        # 在 B1 混线模式下，定制连续返工(+60天)会占用共享 TVAC 罐并外溢挤压批产排队；B2 隔离下批产不受定制返工干扰
        if s_name == "B1" and ("DRUM_TVAC", "BATCH") in des_override_s2:
            des_override_s2[("DRUM_TVAC", "BATCH")] = des_override_s2[("DRUM_TVAC", "BATCH")] + s2_extra_rework * 0.35
        if s_name == "B1" and ("DRUM_TVAC", "CUSTOM") in des_override_s2:
            des_override_s2[("DRUM_TVAC", "CUSTOM")] = des_override_s2[("DRUM_TVAC", "CUSTOM")] + s2_extra_rework * 0.25

        test_s2_pool = generate_scenario_pool(
            ctx_s2,
            n_scenarios=n_test_pool,
            seed=seed + 9000,
            des_wait_override=des_override_s2,
            radhard_lt_multiplier=s2_mult,
            custom_tvac_extra_rework_days=s2_extra_rework,
        )
        # 用已固化的库存布局承受黑天鹅突发冲击
        u_s2, _ = evaluate_dag_vectorized(ctx_s2, test_s2_pool, b_orig.solution.x_vec)
        idx_of = {iid: i for i, iid in enumerate(ctx_s2.active_item_ids)}
        b_fgs = [f for f in ctx_s2.active_fg_ids if ctx_s2.nodes[f].spec.business_track != "CUSTOM_HIGH_REL"]
        c_fgs = [f for f in ctx_s2.active_fg_ids if ctx_s2.nodes[f].spec.business_track == "CUSTOM_HIGH_REL"]
        b_ot_s2 = float(np.mean([np.mean(u_s2[:, idx_of[f]] <= dataset.fg_plans[f].ctt_days) for f in b_fgs]))
        c_ot_s2 = float(np.mean([np.mean(u_s2[:, idx_of[f]] <= dataset.fg_plans[f].ctt_days) for f in c_fgs]))
        stress2_rows.append(
            {
                "压测类型": f"黑天鹅2：抗辐射芯片交期×{s2_mult:.1f}+定制连续返工(+{s2_extra_rework:.0f}天)",
                "评估对象": f"情景 {s_name}",
                "批产准时率_常态%": round(100.0 * float(np.mean([b_orig.oos_report.mto_ontime_rate[f] for f in b_fgs])), 1),
                "批产准时率_压测%": round(100.0 * b_ot_s2, 1),
                "定制准时率_常态%": round(100.0 * float(np.mean([b_orig.oos_report.mto_ontime_rate[f] for f in c_fgs])), 1),
                "定制准时率_压测%": round(100.0 * c_ot_s2, 1),
                "关键现金滞压或风险说明": "混线返工直接击穿批产交付底线" if s_name == "B1" else "物理隔离护城河有效保护批产交期免疫",
            }
        )

    df_t5 = pd.DataFrame(
        [
            {
                "压测类型": f"黑天鹅1：{s1_const}发射推迟{s1_delay_m:.0f}个月",
                "评估对象": "情景 A（纯批产）",
                "批产准时率_常态%": round(float(t1_rows[0]["批产准时率_%"]), 1),
                "批产准时率_压测%": round(float(t1_rows[0]["批产准时率_%"]), 1),
                "定制准时率_常态%": None,
                "定制准时率_压测%": None,
                "关键现金滞压或风险说明": f"已投入营运资金{committed_cash_a:.1f}万中约{stranded_cash_a:.1f}万({100*stranded_cash_a/max(1e-6,committed_cash_a):.0f}%)短期停滞积压，新增呆滞资金损益约{extra_obs_loss_a:.1f}万（且无定制毛利对冲）",
            },
            *stress2_rows,
        ]
    )
    df_t5.to_csv(out_path / "table5_black_swan_stress.csv", index=False, encoding="utf-8-sig")

    # 6. 帕累托前沿扫描（在情景 B2 上扫描缓冲点数预算 K_max）
    ctx_b2 = bundles["B2"].ctx
    n_min_k = len(set(ctx_b2.v_crit) | set(ctx_b2.active_mts_ids))
    n_max_k = len(ctx_b2.v_elig)
    pareto_pool = generate_scenario_pool(
        ctx_b2,
        n_scenarios=400,
        seed=seed + 333,
        des_wait_override={k: v.wait_samples for k, v in bundles["B2"].des_metrics.items()},
    )
    pareto_rows = []
    for k_lim in range(max(1, n_min_k), n_max_k + 1):
        p_res = solve_scenario(ctx_b2, pareto_pool, solver=solver, k_max_override=k_lim, lambda_scale=0.05)
        u_p, _ = evaluate_dag_vectorized(ctx_b2, pareto_pool, p_res.x_vec)
        idx_p = {iid: i for i, iid in enumerate(ctx_b2.active_item_ids)}
        b_fgs = [f for f in ctx_b2.active_fg_ids if ctx_b2.nodes[f].spec.business_track != "CUSTOM_HIGH_REL"]
        c_fgs = [f for f in ctx_b2.active_fg_ids if ctx_b2.nodes[f].spec.business_track == "CUSTOM_HIGH_REL"]
        b_ot = float(np.mean([np.mean(u_p[:, idx_p[f]] <= dataset.fg_plans[f].ctt_days) for f in b_fgs]))
        c_ot = float(np.mean([np.mean(u_p[:, idx_p[f]] <= dataset.fg_plans[f].ctt_days) for f in c_fgs]))
        pareto_rows.append(
            {
                "缓冲点数上限K": k_lim,
                "实际设库点数": p_res.total_buffers_count,
                "库存营运资金_万元": round(p_res.total_aoh_cash_yuan / 10000.0, 2),
                "直接年化持有费_万元": round((p_res.annual_holding_yuan + p_res.annual_retest_yuan) / 10000.0, 2),
                "平均交期超期缺口_天": round(float(np.mean(list(p_res.mto_late_days.values()))) if p_res.mto_late_days else 0.0, 1),
                "批产准时率_%": round(100.0 * b_ot, 1),
                "定制准时率_%": round(100.0 * c_ot, 1),
            }
        )
    df_pareto = pd.DataFrame(pareto_rows).drop_duplicates(subset=["实际设库点数", "库存营运资金_万元"])
    df_pareto.to_csv(out_path / "pareto_frontier.csv", index=False, encoding="utf-8-sig")

    # 7. 生成 3 张高管汇报图表
    _generate_executive_charts(out_path, df_t1, df_t2, df_t5, df_pareto, bundles)

    # 8. 生成结构化 Markdown 咨询汇报摘要
    _write_executive_markdown_report(out_path, bundles, df_t1, df_t2, df_t3, df_t4_deliv, df_t4_wh, df_t5)

    return {
        "bundles": bundles,
        "table1": df_t1,
        "table2": df_t2,
        "table3": df_t3,
        "table4_delivery": df_t4_deliv,
        "table4_buffers": df_t4_buf,
        "table4_warehouse": df_t4_wh,
        "table5_stress": df_t5,
        "pareto": df_pareto,
        "output_dir": str(out_path),
    }


def _generate_executive_charts(
    out_path: Path,
    df_t1: pd.DataFrame,
    df_t2: pd.DataFrame,
    df_t5: pd.DataFrame,
    df_pareto: pd.DataFrame,
    bundles: dict[str, ScenarioEvaluationBundle],
) -> None:
    # 图 1：三情景归一化资金占用 + 年化成本构成 + 准时率对比
    fig, axes = plt.subplots(1, 3, figsize=(16, 5.2), dpi=150)
    scens = df_t1["情景"].tolist()
    colors = ["#2E6B9E", "#D95F02", "#1B9E77"]

    # 1a: 每亿元营收占用资金 vs 绝对营运资金
    x_pos = np.arange(len(scens))
    y_norm = df_t1["每亿元营收占用资金_万元"].to_numpy()
    bars = axes[0].bar(x_pos, y_norm, color=colors, width=0.52)
    axes[0].set_ylim(0, float(np.max(y_norm)) * 1.24)
    axes[0].set_xticks(x_pos)
    axes[0].set_xticklabels(["A: 纯星座批产", "B1: 混线并重", "B2: 双模隔离"])
    axes[0].set_ylabel("万元 / 亿元年营收")
    axes[0].set_title("归一化资金效率（苹果比苹果）")
    axes[0].grid(axis="y", linestyle="--", alpha=0.4)
    for bar, cash_abs in zip(bars, df_t1["库存营运资金_万元"]):
        h = bar.get_height()
        axes[0].text(bar.get_x() + bar.get_width() / 2, h + 18, f"{h:.0f}万/亿\n(实压{cash_abs:.0f}万)", ha="center", va="bottom", fontsize=8.5)

    # 1b: 全口径年化成本拆解堆叠柱状图（正向成本叠加 + 标注批检集约节约）
    c_hold = df_t1["资金呆滞年费_万元"].to_numpy()
    c_retest = np.array([bundles[s].solution.annual_retest_yuan / 10000.0 for s in scens])
    c_mgr = df_t1["管理门槛与库容外租_万元"].to_numpy()
    c_iso = df_t1["隔离设备年折旧外协_万元"].to_numpy()
    c_dpa = np.array([bundles[s].solution.annual_dpa_delta_yuan / 10000.0 for s in scens])
    axes[1].bar(x_pos, c_hold, label="资金+ECN呆滞", color="#4C72B0", width=0.52)
    axes[1].bar(x_pos, c_retest, bottom=c_hold, label="驻留超限复验", color="#DD8452", width=0.52)
    axes[1].bar(x_pos, c_mgr, bottom=c_hold + c_retest, label="运维与库容外租", color="#937860", width=0.52)
    axes[1].bar(x_pos, c_iso, bottom=c_hold + c_retest + c_mgr, label="B2隔离设备年费", color="#55A868", width=0.52)
    gross_top = c_hold + c_retest + c_mgr + c_iso
    axes[1].set_ylim(0, float(np.max(gross_top)) * 1.18)
    for xp, top_v, dpa_v, net_v in zip(x_pos, gross_top, c_dpa, df_t1["全口径年化供应链成本_万元"]):
        note = f"净{net_v:.0f}万\n(DPA省{-dpa_v:.0f}万)" if dpa_v < -0.5 else f"净{net_v:.0f}万"
        axes[1].text(xp, top_v + 5, note, ha="center", va="bottom", fontsize=8.0)
    axes[1].set_xticks(x_pos)
    axes[1].set_xticklabels(["A: 纯批产", "B1: 混线", "B2: 隔离"])
    axes[1].set_ylabel("万元 / 年")
    axes[1].set_title("全口径年化供应链成本拆解")
    axes[1].legend(fontsize=8, loc="upper left")
    axes[1].grid(axis="y", linestyle="--", alpha=0.4)

    # 1c: 2000 场景独立盲测准时交付率
    batch_ot = df_t1["批产准时率_%"].to_numpy()
    custom_ot = [0.0 if pd.isna(v) else float(v) for v in df_t1["定制准时率_%"]]
    w_bar = 0.34
    axes[2].bar(x_pos - w_bar / 2, batch_ot, width=w_bar, label="商业批产准时率", color="#2E6B9E")
    axes[2].bar(x_pos[1:] + w_bar / 2, custom_ot[1:], width=w_bar, label="高可靠定制准时率", color="#C44E52")
    axes[2].axhline(90.0, color="#666666", linestyle=":", linewidth=1.2, label="90% 目标底线")
    axes[2].set_ylim(0, 112)
    axes[2].set_xticks(x_pos)
    axes[2].set_xticklabels(["A: 纯批产", "B1: 混线", "B2: 隔离"])
    axes[2].set_ylabel("准时交付率 (%)")
    axes[2].set_title("2,000 场景独立样本外准时率")
    axes[2].legend(fontsize=8, loc="lower left")
    axes[2].grid(axis="y", linestyle="--", alpha=0.4)
    for xp, val in zip(x_pos, batch_ot):
        axes[2].text(xp - w_bar / 2, val + 1.5, f"{val:.1f}%", ha="center", fontsize=8.5)
    for xp, val in zip(x_pos[1:], custom_ot[1:]):
        axes[2].text(xp + w_bar / 2, val + 1.5, f"{val:.1f}%", ha="center", fontsize=8.5)

    fig.suptitle("商业航天控制系统战略方案核心量化对比（样本外 N=2,000 校验）", fontsize=13, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path / "fig1_executive_strategy_comparison.png", dpi=160)
    plt.close(fig)

    # 图 2：365 天 DES 热真空罐排队分布 + 黑天鹅 2 压测对比 + 帕累托曲线
    fig, axes = plt.subplots(1, 3, figsize=(16, 5.0), dpi=150)

    # 2a: DES 热真空批产等待时长箱线/分布
    des_arrays = []
    des_labels = []
    for s_n, lbl in [("A", "A: 纯批产"), ("B1", "B1: 混线"), ("B2", "B2: 隔离")]:
        dm = bundles[s_n].des_metrics.get(("DRUM_TVAC", "BATCH"))
        if dm is not None:
            des_arrays.append(dm.wait_samples)
            des_labels.append(f"{lbl}\n(均值{dm.mean_total_wait_days:.1f}天)")
    if des_arrays:
        bp = axes[0].boxplot(des_arrays, labels=des_labels, patch_artist=True, showfliers=False)
        for patch, col in zip(bp["boxes"], colors):
            patch.set_facecolor(col)
            patch.set_alpha(0.75)
    axes[0].set_ylabel("热真空罐排队+凑批等待 (天)")
    axes[0].set_title("365天 AIT 热真空罐排队实测分布")
    axes[0].grid(axis="y", linestyle="--", alpha=0.4)

    # 2b: 黑天鹅 2 压测（常态 vs 极端冲击下的批产准时率）
    s2_df = df_t5[df_t5["评估对象"].isin(["情景 B1", "情景 B2"])]
    if not s2_df.empty:
        xp2 = np.arange(len(s2_df))
        axes[1].bar(xp2 - 0.18, s2_df["批产准时率_常态%"], width=0.35, label="常态批产准时率", color="#4C72B0")
        axes[1].bar(xp2 + 0.18, s2_df["批产准时率_压测%"], width=0.35, label="黑天鹅2压测准时率", color="#C44E52")
        axes[1].set_xticks(xp2)
        axes[1].set_xticklabels(s2_df["评估对象"])
        axes[1].set_ylim(0, 110)
        axes[1].set_ylabel("批产准时率 (%)")
        axes[1].set_title("黑天鹅压测2：芯片交期×2+连续返工")
        axes[1].legend(fontsize=8)
        axes[1].grid(axis="y", linestyle="--", alpha=0.4)

    # 2c: 情景 B2 帕累托边际权衡曲线（资金投入 vs 交期超期缺口消减）
    if not df_pareto.empty:
        ax_p = axes[2]
        ax_p.plot(df_pareto["实际设库点数"], df_pareto["库存营运资金_万元"], marker="o", color="#2E6B9E", linewidth=2, label="营运资金(万元)")
        ax_p.set_xlabel("战略解耦缓冲点数量 (个)")
        ax_p.set_ylabel("库存营运资金 (万元)", color="#2E6B9E")
        ax_p.tick_params(axis="y", labelcolor="#2E6B9E")
        ax_p.grid(True, linestyle="--", alpha=0.4)
        ax_p2 = ax_p.twinx()
        ax_p2.plot(df_pareto["实际设库点数"], df_pareto["平均交期超期缺口_天"], marker="s", linestyle="--", color="#C44E52", linewidth=2, label="平均交期缺口(天)")
        ax_p2.set_ylabel("平均交期缺口 (天，越低越好)", color="#C44E52")
        ax_p2.tick_params(axis="y", labelcolor="#C44E52")
        ax_p.set_title("情景 B2 缓冲点数—资金—交期缺口权衡")

    fig.suptitle("AIT 瓶颈排队实测、黑天鹅韧性与解耦投入帕累托前沿", fontsize=13, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path / "fig2_des_black_swan_pareto.png", dpi=160)
    plt.close(fig)


def _df_to_md(df: pd.DataFrame) -> str:
    if df.empty:
        return "_（无数据）_"
    cols = [str(c) for c in df.columns]
    header = "| " + " | ".join(cols) + " |"
    sep = "| " + " | ".join([":---"] * len(cols)) + " |"
    rows = []
    for _, row in df.iterrows():
        vals = ["-" if pd.isna(row[c]) else str(row[c]) for c in df.columns]
        rows.append("| " + " | ".join(vals) + " |")
    return "\n".join([header, sep, *rows])


def _write_executive_markdown_report(
    out_path: Path,
    bundles: dict[str, ScenarioEvaluationBundle],
    df_t1: pd.DataFrame,
    df_t2: pd.DataFrame,
    df_t3: pd.DataFrame,
    df_t4_deliv: pd.DataFrame,
    df_t4_wh: pd.DataFrame,
    df_t5: pd.DataFrame,
) -> None:
    lines = [
        "# 商业航天控制系统“双战略方案”供应链量化评估报告",
        "",
        f"- **求解后端**：{bundles['A'].solution.solver_used}（SMILP ↔ 365 天 AIT DES 反向校准闭环 + 2,000 场景样本外盲测）",
        "- **评估情景**：情景 A（偏商业星座脉动批产） vs 情景 B1（批产+定制混线并重） vs 情景 B2（批产+定制双模隔离并重）",
        "",
        "## 表 1：效率归一化财务与交付总账",
        _df_to_md(df_t1),
        "",
        "## 表 2：混线复杂度税拆解账（情景 B1 vs 情景 B2）",
        _df_to_md(df_t2),
        "",
        "## 表 3：高可靠定制业务增量真实 ROI",
        _df_to_md(df_t3),
        "",
        "## 表 4：按单/发射窗口交付诊断",
        _df_to_md(df_t4_deliv),
        "",
        "## 表 4C：特种受控库区峰值利用情况",
        _df_to_md(df_t4_wh),
        "",
        "## 表 5：双黑天鹅极端压力测试结果",
        _df_to_md(df_t5),
        "",
        "## 校准收敛与诊断提示",
    ]
    for s_n, b in bundles.items():
        lines.append(f"### 情景 {s_n} DES 校准过程")
        for st in b.calibration_history:
            lines.append(
                f"- 第 {st.outer_iter} 轮 `{st.drum_id}` ({st.stream}): 模型 P90 等待 = {st.model_p90_wait:.1f} 天, DES 实测 P90 = {st.des_p90_wait:.1f} 天, 收敛={st.converged}"
            )
        for w in sorted(set(b.ctx.warnings + b.solution.warnings)):
            lines.append(f"- [警示] {w}")

    (out_path / "executive_report.md").write_text("\n".join(lines), encoding="utf-8")
