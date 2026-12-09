"""通用多层级深 BOM 基线求解器入口（支持 assets/data_templates 9表模板及高仿真大规模压力测试）。"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from src.milp_solver import OptimizationResult, solve_scenario
from src.preprocess import ScenarioContext, preprocess_scenario
from src.queue_scenarios import generate_scenario_pool
from src.schema import (
    BomEdge,
    DrumResourceSpec,
    FgPlanSpec,
    ItemSpec,
    LeadTimeParams,
    SupplyChainDataset,
    WarehouseZoneSpec,
    _kahn_topological_sort,
    load_generic_dataset,
)
from src.validator_des import OutOfSampleReport, run_out_of_sample_validation


def generate_synthetic_deep_bom_dataset(
    n_families: int = 4,
    fgs_per_family: int = 8,
    layers: int = 6,
    seed: int = 2026,
) -> SupplyChainDataset:
    """生成多产品大类、深层级含跨品共用件与独立分量的基准数据集，用于压测连通分量分解与切平面效率。"""
    rng = np.random.default_rng(seed)
    items: dict[str, ItemSpec] = {}
    bom_edges: list[BomEdge] = []
    fg_plans: dict[str, FgPlanSpec] = {}
    lt_params: dict[str, LeadTimeParams] = {}

    wh_zones = {
        "WH_STD": WarehouseZoneSpec("WH_STD", "标准成品原料综合库", "STD", "PALLET", 100000.0, 0.90, "PEAK_OH", 5000.0),
    }
    drums: dict[str, DrumResourceSpec] = {}

    # 最后 1 个大类独立（不共享共用件），前 n_families-1 个大类共享若干底层原料以触发局部耦合+局部分解
    shared_raws = [f"RAW_SHARED_{k}" for k in range(1, 5)]
    for rid in shared_raws:
        items[rid] = ItemSpec(
            item_id=rid, item_name=rid, item_type="RAW", business_track="BATCH_CONSTELLATION",
            product_family="COMMON", quality_grade="STD", qualification_group="STD", fulfillment_mode="NA",
            uom="PCS", is_eligible_buffer=True, design_freeze_status="FROZEN", is_critical_buffer=False,
            is_single_source=False, export_control_flag=False, regime_override="AUTO",
            discrete_wave_protect_count=1, discrete_reserve_qty_override=None,
            purchase_price=float(rng.uniform(20.0, 80.0)), unit_screening_var_cost=0.0, external_var_cost=0.0,
            obsolescence_risk_rate=0.02, moq=50.0, order_cycle_days=7.0, fixed_dpa_sample_qty=0, dpa_test_fee_per_lot=0.0,
            nominal_lt_days=22.0, lt_category="LONG", ltf_override=None, supply_variability_tier="MEDIUM",
            setup_mgmt_cost_yr=3000.0, warehouse_zone_id=None, unit_storage_cap=0.0,
            expiry_action="NONE", shelf_life_days=9999.0, min_remaining_shelf_life_days=0.0,
            shelf_life_safety_ratio=1.0, retest_cycle_days=0.0, retest_cost_per_unit=0.0, retest_lt_days=0.0,
            max_date_code_years=99.0, drum_resource_id=None, supplier_or_line_group="SUP_SHARED",
            is_current_buffered=True,
        )
        lt_params[rid] = LeadTimeParams(rid, 0.0, 20.0, 29.0, 0.0, "LOGNORMAL", 0.02, 5.0, 10.0, 0.5)

    for fam in range(1, n_families + 1):
        # 每大类构造 layers-1 层中间半成品 + 底层原料
        prev_layer_nodes: list[str] = []
        # 底层专有原料
        for r_idx in range(1, 4):
            rid = f"RAW_F{fam}_{r_idx}"
            items[rid] = ItemSpec(
                item_id=rid, item_name=rid, item_type="RAW", business_track="BATCH_CONSTELLATION",
                product_family=f"FAM_{fam}", quality_grade="STD", qualification_group="STD", fulfillment_mode="NA",
                uom="PCS", is_eligible_buffer=True, design_freeze_status="FROZEN", is_critical_buffer=False,
                is_single_source=False, export_control_flag=False, regime_override="AUTO",
                discrete_wave_protect_count=1, discrete_reserve_qty_override=None,
                purchase_price=float(rng.uniform(15.0, 60.0)), unit_screening_var_cost=0.0, external_var_cost=0.0,
                obsolescence_risk_rate=0.02, moq=30.0, order_cycle_days=7.0, fixed_dpa_sample_qty=0, dpa_test_fee_per_lot=0.0,
                nominal_lt_days=14.0, lt_category="MEDIUM", ltf_override=None, supply_variability_tier="LOW",
                setup_mgmt_cost_yr=3000.0, warehouse_zone_id=None, unit_storage_cap=0.0,
                expiry_action="NONE", shelf_life_days=9999.0, min_remaining_shelf_life_days=0.0,
                shelf_life_safety_ratio=1.0, retest_cycle_days=0.0, retest_cost_per_unit=0.0, retest_lt_days=0.0,
                max_date_code_years=99.0, drum_resource_id=None, supplier_or_line_group=f"SUP_F{fam}",
                is_current_buffered=True,
            )
            lt_params[rid] = LeadTimeParams(rid, 0.0, 14.0, 20.0, 0.0, "LOGNORMAL", 0.0, 0.0, 0.0, 0.4)
            prev_layer_nodes.append(rid)

        if fam < n_families:
            prev_layer_nodes.extend(shared_raws[:2])

        for lv in range(layers - 2, 0, -1):
            curr_nodes: list[str] = []
            cnt = max(2, min(4, fgs_per_family // 2))
            for k in range(1, cnt + 1):
                nid = f"INT_F{fam}_L{lv}_{k}"
                items[nid] = ItemSpec(
                    item_id=nid, item_name=nid, item_type="INT", business_track="BATCH_CONSTELLATION",
                    product_family=f"FAM_{fam}", quality_grade="STD", qualification_group="STD", fulfillment_mode="NA",
                    uom="PCS", is_eligible_buffer=(lv % 2 == 1), design_freeze_status="FROZEN", is_critical_buffer=False,
                    is_single_source=False, export_control_flag=False, regime_override="AUTO",
                    discrete_wave_protect_count=1, discrete_reserve_qty_override=None,
                    purchase_price=0.0, unit_screening_var_cost=0.0, external_var_cost=float(rng.uniform(5.0, 15.0)),
                    obsolescence_risk_rate=0.03, moq=20.0, order_cycle_days=5.0, fixed_dpa_sample_qty=0, dpa_test_fee_per_lot=0.0,
                    nominal_lt_days=4.5, lt_category="SHORT", ltf_override=None, supply_variability_tier="LOW",
                    setup_mgmt_cost_yr=3000.0, warehouse_zone_id=None, unit_storage_cap=0.0,
                    expiry_action="NONE", shelf_life_days=9999.0, min_remaining_shelf_life_days=0.0,
                    shelf_life_safety_ratio=1.0, retest_cycle_days=0.0, retest_cost_per_unit=0.0, retest_lt_days=0.0,
                    max_date_code_years=99.0, drum_resource_id=None, supplier_or_line_group=f"LINE_F{fam}",
                    is_current_buffered=False,
                )
                lt_params[nid] = LeadTimeParams(nid, 0.0, 4.5, 6.5, 0.0, "LOGNORMAL", 0.0, 0.0, 0.0, 0.3)
                # 连向下一层2个子件构造并行分支
                c1 = prev_layer_nodes[k % len(prev_layer_nodes)]
                c2 = prev_layer_nodes[(k + 1) % len(prev_layer_nodes)]
                for ch in {c1, c2}:
                    bom_edges.append(BomEdge(nid, ch, 1.0, 0.01, 1.0))
                curr_nodes.append(nid)
            prev_layer_nodes = curr_nodes

        for f_idx in range(1, fgs_per_family + 1):
            fid = f"FG_F{fam}_{f_idx}"
            is_mts = f_idx <= 2
            items[fid] = ItemSpec(
                item_id=fid, item_name=fid, item_type="FG", business_track="BATCH_CONSTELLATION",
                product_family=f"FAM_{fam}", quality_grade="STD", qualification_group="STD",
                fulfillment_mode="MTS" if is_mts else "MTO", uom="PCS",
                is_eligible_buffer=is_mts, design_freeze_status="FROZEN", is_critical_buffer=False,
                is_single_source=False, export_control_flag=False,
                regime_override="FLOW_FDU" if is_mts else "ZERO_STOCK_ETO",
                discrete_wave_protect_count=1, discrete_reserve_qty_override=None,
                purchase_price=0.0, unit_screening_var_cost=0.0, external_var_cost=10.0,
                obsolescence_risk_rate=0.05, moq=10.0, order_cycle_days=0.0, fixed_dpa_sample_qty=0, dpa_test_fee_per_lot=0.0,
                nominal_lt_days=4.0, lt_category="SHORT", ltf_override=None, supply_variability_tier="LOW",
                setup_mgmt_cost_yr=3000.0, warehouse_zone_id=None, unit_storage_cap=0.0,
                expiry_action="NONE", shelf_life_days=9999.0, min_remaining_shelf_life_days=0.0,
                shelf_life_safety_ratio=1.0, retest_cycle_days=0.0, retest_cost_per_unit=0.0, retest_lt_days=0.0,
                max_date_code_years=99.0, drum_resource_id=None, supplier_or_line_group=f"ASM_F{fam}",
                is_current_buffered=is_mts,
            )
            lt_params[fid] = LeadTimeParams(fid, 0.0, 4.0, 5.5, 0.0, "LOGNORMAL", 0.0, 0.0, 0.0, 0.3)
            for ch in prev_layer_nodes:
                bom_edges.append(BomEdge(fid, ch, 1.0, 0.01, 1.0))

            adu = float(rng.uniform(6.0, 18.0))
            fg_plans[fid] = FgPlanSpec(
                item_id=fid, business_track="BATCH_CONSTELLATION", horizon_days=365.0,
                planned_horizon_qty=adu * 365.0, wave_cycle_days=1.0, typical_wave_qty=0.0,
                plan_fulfillment_gamma=1.0, past_adu_ref=adu, wave_error_std_qty=adu * 0.35,
                eol_days_remaining=9999.0, ctt_days=0.0 if is_mts else 12.0,
                target_confidence_alpha=0.90, late_penalty_per_day=500000.0,
                demand_corr_group=f"FAM_{fam}", unit_selling_price=0.1, unit_gross_margin=0.03,
            )

    topo, rev_topo, ch_map, pa_map = _kahn_topological_sort(set(items.keys()), bom_edges)
    corr_groups = sorted({p.demand_corr_group for p in fg_plans.values()})
    corr_mat = np.eye(len(corr_groups)) + 0.15 * (1.0 - np.eye(len(corr_groups)))
    policy = {
        "time_calendar_basis": "CALENDAR_DAYS",
        "fdu_calibration_mode": "PURE_FORWARD",
        "blended_forward_weight_theta": 0.70,
        "flow_min_horizon_qty_threshold": 12.0,
        "wacc_annual_rate": 0.08,
        "default_lambda_yr_cost": 3000.0,
        "max_total_buffers_kmax": None,
        "default_alpha_batch": 0.90,
        "default_alpha_custom": 0.95,
        "risk_measure_mode": "CVAR",
        "ltf_mode": "FIXED_TIER",
        "ltf_short_val": 0.70,
        "ltf_medium_val": 0.50,
        "ltf_long_val": 0.30,
        "ltf_ultra_long_val": 0.15,
        "vf_low_val": 0.25,
        "vf_medium_val": 0.50,
        "vf_high_val": 0.75,
        "cv_threshold_low": 0.30,
        "cv_threshold_high": 0.70,
        "fifo_retest_safe_ratio": 0.85,
        "default_mto_late_penalty": 1_000_000.0,
        "default_sl_penalty": 5_000_000.0,
        "default_drum_penalty": 2_000_000.0,
    }
    return SupplyChainDataset(
        items=items, bom_edges=bom_edges, fg_plans=fg_plans, missions=[],
        corr_groups=corr_groups, corr_matrix=corr_mat, lt_params=lt_params,
        warehouse_zones=wh_zones, drum_resources=drums, policy=policy,
        topo_order=topo, rev_topo_order=rev_topo, children_map=ch_map, parents_map=pa_map,
        dataset_mode="generic",
    )


def run_generic_baseline(
    data_dir: str | Path = r"c:\AI\DDMRP\assets\data_templates",
    solver: str = "gurobi",
    n_train: int = 400,
    n_test: int = 2000,
    seed: int = 42,
) -> tuple[ScenarioContext, OptimizationResult, OutOfSampleReport]:
    """运行通用制造 9 表模板优化并执行 2,000 场景独立盲测。"""
    ds = load_generic_dataset(data_dir)
    ctx = preprocess_scenario(ds, "GENERIC")
    pool = generate_scenario_pool(ctx, n_scenarios=n_train, seed=seed)
    res = solve_scenario(ctx, pool, solver=solver)
    oos = run_out_of_sample_validation(ctx, res, {}, n_test=n_test, seed=seed + 5000)
    return ctx, res, oos


def main() -> None:
    parser = argparse.ArgumentParser(description="DDMRP 通用深 BOM 基线模型运行器")
    parser.add_argument("--data-dir", type=str, default=r"c:\AI\DDMRP\assets\data_templates")
    parser.add_argument("--solver", type=str, default="gurobi", choices=["gurobi", "auto", "cplex", "highs"])
    args = parser.parse_args()

    ctx, res, oos = run_generic_baseline(args.data_dir, solver=args.solver)
    print(f"=== 通用基线优化完成 ({res.solver_used}, 耗时 {res.solve_time_sec:.3f}s) ===")
    print(f"启用缓冲点数: {res.total_buffers_count}, 营运资金: {res.total_aoh_cash_yuan:,.0f} 元, 年化成本: {res.objective_annual_yuan:,.0f} 元/年")
    print(f"相对基线节现: {oos.cash_saving_vs_baseline_yuan:,.0f} 元, 平均 FDR: {oos.avg_buffer_fdr:.2%}")
    for fid, rate in oos.mto_ontime_rate.items():
        print(f"  MTO 成品 {fid}: 准时率 = {rate:.1%}, P90={oos.mto_realized_p90[fid]:.1f}天, CVaR={oos.mto_realized_cvar[fid]:.1f}天")


if __name__ == "__main__":
    main()
