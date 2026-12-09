"""自动化数学与工程校验测试套件：覆盖预处理、FDU三模式、PSD投影、多求解器一致性、SOS2/EXACT_VAR、DES闭环与双战略评估。"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.baseline_runner import generate_synthetic_deep_bom_dataset, run_generic_baseline
from src.milp_solver import check_gurobi_available, solve_scenario, solve_single_pool
from src.preprocess import preprocess_scenario
from src.queue_scenarios import evaluate_dag_vectorized, generate_scenario_pool, weighted_cvar
from src.schema import load_aerospace_dataset, nearest_psd_projection
from src.strategy_eval import run_full_dual_strategy_evaluation


def test_nearest_psd_and_fdu_modes():
    # 1. 非半正定矩阵投影校验
    bad_corr = np.array([[1.0, 0.9, 0.9], [0.9, 1.0, -0.8], [0.9, -0.8, 1.0]])
    assert np.min(np.linalg.eigvalsh(bad_corr)) < 0
    proj, adjusted = nearest_psd_projection(bad_corr)
    assert adjusted
    assert np.min(np.linalg.eigvalsh(proj)) >= -1e-9

    # 2. 商业航天数据加载 + 三种 FDU 模式校验
    ds = load_aerospace_dataset(r"c:\AI\DDMRP\assets\aerospace_templates")
    for mode in ("PURE_FORWARD", "GAMMA_CALIBRATED", "BLENDED"):
        ds_m = copy.deepcopy(ds)
        ds_m.policy["fdu_calibration_mode"] = mode
        ctx = preprocess_scenario(ds_m, "B2")
        assert ctx.nodes["MOD-PWR-STD"].fdu > 0
        # 质量防火墙及跨轨真实池化：MOD-PWR-STD 的池化 CV 应低于单一成品 FG-OBC-BATCH
        assert ctx.nodes["MOD-PWR-STD"].cv < ctx.nodes["FG-OBC-BATCH"].cv + 1e-6
        # PENDING_ECN 强制分流至 ZERO_STOCK_ETO
        assert ctx.nodes["MOD-OBC-PCBA-CUST"].regime == "ZERO_STOCK_ETO"
        # 超长交期宇航芯片自动分流至 DISCRETE_RESERVE
        assert ctx.nodes["RAW-FPGA-RH"].regime == "DISCRETE_RESERVE"
        assert ctx.nodes["RAW-MEM-RH"].regime == "DISCRETE_RESERVE"
    print("[PASS] test_nearest_psd_and_fdu_modes")


def test_cplex_vs_highs_equivalence_and_modes():
    ds = load_aerospace_dataset(r"c:\AI\DDMRP\assets\aerospace_templates")
    ctx = preprocess_scenario(ds, "B2")
    pool = generate_scenario_pool(ctx, n_scenarios=60, seed=123)

    res_cpx = solve_single_pool(ctx, pool, solver="cplex")
    res_hgs = solve_single_pool(ctx, pool, solver="highs")

    assert res_cpx.total_buffers_count == res_hgs.total_buffers_count
    rel_gap = abs(res_cpx.objective_annual_yuan - res_hgs.objective_annual_yuan) / max(1.0, res_cpx.objective_annual_yuan)
    assert rel_gap < 1e-3, f"CPLEX vs HiGHS gap={rel_gap}"

    g_ok, _ = check_gurobi_available()
    if g_ok:
        res_grb = solve_single_pool(ctx, pool, solver="gurobi")
        rel_gap_g = abs(res_grb.objective_annual_yuan - res_cpx.objective_annual_yuan) / max(1.0, res_cpx.objective_annual_yuan)
        assert rel_gap_g < 1e-3, f"Gurobi vs CPLEX gap={rel_gap_g}"
        print(f"  Gurobi={res_grb.objective_annual_yuan:,.1f} matches CPLEX & HiGHS (rel_gap={rel_gap_g:.2e})")

    # 校验约束核心物理恒等式：u_i + d_i >= t_i 且 x_i=1 => u_i=0
    u_mat, d_mat = evaluate_dag_vectorized(ctx, pool, res_cpx.x_vec)
    for col, iid in enumerate(ctx.active_item_ids):
        if res_cpx.x_vec[col] == 1:
            assert np.all(u_mat[:, col] == 0.0)
        else:
            assert np.all(d_mat[:, col] == 0.0)

    # 验证 SOS2_PIECEWISE 与 EXACT_VAR 模式均可无报错求解
    ds_sos = copy.deepcopy(ds)
    ds_sos.policy["ltf_mode"] = "SOS2_PIECEWISE"
    ctx_sos = preprocess_scenario(ds_sos, "A")
    pool_sos = generate_scenario_pool(ctx_sos, n_scenarios=40, seed=7)
    res_sos = solve_single_pool(ctx_sos, pool_sos, solver="highs")
    assert res_sos.total_buffers_count >= len(ctx_sos.v_crit)

    ds_var = copy.deepcopy(ds)
    ds_var.policy["risk_measure_mode"] = "EXACT_VAR"
    ctx_var = preprocess_scenario(ds_var, "A")
    pool_var = generate_scenario_pool(ctx_var, n_scenarios=40, seed=7)
    res_var = solve_single_pool(ctx_var, pool_var, solver="cplex")
    assert res_var.total_buffers_count >= len(ctx_var.v_crit)

    print(f"[PASS] test_cplex_vs_highs_equivalence_and_modes (CPLEX={res_cpx.objective_annual_yuan:,.1f}, HiGHS={res_hgs.objective_annual_yuan:,.1f})")


def test_generic_baseline_and_large_component_decomp():
    # 1. 通用 9 表模板
    ctx_g, res_g, oos_g = run_generic_baseline(r"c:\AI\DDMRP\assets\data_templates", solver="cplex", n_train=200, n_test=1000)
    assert res_g.total_buffers_count >= len(ctx_g.v_crit)
    assert oos_g.n_test_scenarios == 1000

    # 2. 合成多产品大类深 BOM（含独立连通分量 + 切平面 500 场景）
    ds_big = generate_synthetic_deep_bom_dataset(n_families=4, fgs_per_family=6, layers=6)
    ctx_big = preprocess_scenario(ds_big, "GENERIC")
    assert len(ctx_big.components) == 2, f"Expected 2 components, got {len(ctx_big.components)}"
    assert ctx_big.can_decompose_components
    pool_big = generate_scenario_pool(ctx_big, n_scenarios=500, seed=88)
    res_big = solve_scenario(ctx_big, pool_big, solver="cplex")
    assert res_big.total_buffers_count > 0
    print(f"[PASS] test_generic_baseline_and_large_component_decomp (items={len(ctx_big.active_item_ids)}, comps={len(ctx_big.components)}, time={res_big.solve_time_sec:.2f}s)")


def test_full_aerospace_dual_strategy():
    ds = load_aerospace_dataset(r"c:\AI\DDMRP\assets\aerospace_templates")
    out_dir = r"c:\AI\DDMRP\output\aerospace_eval"
    res = run_full_dual_strategy_evaluation(
        ds, output_dir=out_dir, solver="cplex", n_train_pool=600, n_test_pool=2000, seed=42
    )
    t1 = res["table1"]
    assert len(t1) == 3
    # 验证隔离模式 B2 相比混线模式 B1 显著提升或恢复批产准时率
    ot_b1 = float(t1.loc[t1["情景"] == "B1", "批产准时率_%"].iloc[0])
    ot_b2 = float(t1.loc[t1["情景"] == "B2", "批产准时率_%"].iloc[0])
    assert ot_b2 > ot_b1, f"Expected B2 batch ontime ({ot_b2}%) > B1 ({ot_b1}%)"
    # 验证长效期硬报废原料 RAW-EPOXY-SPACE（MOQ=4kg > 38.25天效期覆盖）未被误囤货
    b2_buf = res["table4_buffers"]
    epoxy_x = int(b2_buf.loc[(b2_buf["情景"] == "B2") & (b2_buf["物料编码"] == "RAW-EPOXY-SPACE"), "是否设库x"].iloc[0])
    assert epoxy_x == 0, "RAW-EPOXY-SPACE 违反保质期红线却被设库！"
    assert Path(out_dir, "fig1_executive_strategy_comparison.png").exists()
    assert Path(out_dir, "fig2_des_black_swan_pareto.png").exists()
    assert Path(out_dir, "executive_report.md").exists()
    print(f"[PASS] test_full_aerospace_dual_strategy (B1 batch OT={ot_b1}% -> B2 batch OT={ot_b2}%)")


if __name__ == "__main__":
    g_ok, g_msg = check_gurobi_available()
    print(f"Gurobi check in sandbox: ok={g_ok}, detail={g_msg}")
    test_nearest_psd_and_fdu_modes()
    test_cplex_vs_highs_equivalence_and_modes()
    test_generic_baseline_and_large_component_decomp()
    test_full_aerospace_dual_strategy()
    print("\nALL ENGINE TESTS PASSED!")
