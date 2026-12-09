"""365天 AIT 瓶颈离散事件仿真器（DES）、SMILP↔DES 阻尼反向校准闭环及 2,000 场景样本外盲测模块。"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from src.milp_solver import OptimizationResult, solve_scenario
from src.preprocess import ScenarioContext
from src.queue_scenarios import (
    ScenarioPool,
    apply_des_damping_to_pool,
    evaluate_dag_vectorized,
    generate_scenario_pool,
    weighted_cvar,
)


@dataclass
class DesDrumMetrics:
    """单个 (drum_id, stream) 在 365 天离散事件仿真中的实测排队表现。"""

    drum_id: str
    stream: str  # BATCH / CUSTOM
    simulated_runs: int
    empirical_utilization: float
    empirical_ca2: float
    mean_batching_wait_days: float
    mean_chamber_wait_days: float
    mean_total_wait_days: float
    p90_total_wait_days: float
    wait_samples: np.ndarray


@dataclass
class DesCalibrationStep:
    """单轮 SMILP ↔ DES 外层校准记录。"""

    outer_iter: int
    drum_id: str
    stream: str
    model_p90_wait: float
    des_p90_wait: float
    abs_diff: float
    rel_diff: float
    converged: bool


@dataclass
class OutOfSampleReport:
    """2,000 场景独立样本外盲测报告。"""

    n_test_scenarios: int
    mto_ontime_rate: dict[str, float]
    mto_realized_cvar: dict[str, float]
    mto_realized_p90: dict[str, float]
    mto_realized_mean: dict[str, float]
    buffer_fdr: dict[str, float]
    buffer_overshoot_mean: dict[str, float]
    avg_buffer_fdr: float
    baseline_aoh_cash_yuan: float
    baseline_annual_cost_yuan: float
    baseline_mto_ontime_avg: float
    cash_saving_vs_baseline_yuan: float
    annual_saving_vs_baseline_yuan: float
    des_metrics: dict[tuple[str, str], DesDrumMetrics]


def _estimate_upstream_arrival_jitter(
    ctx: ScenarioContext,
    x_vec: np.ndarray,
    drum_id: str,
    stream: str,
) -> tuple[float, float]:
    """根据当前解耦点布局 x_vec 计算到达瓶颈设备前的未解耦来料波动 std（天）与到达变异系数平方。"""
    idx_of = {iid: i for i, iid in enumerate(ctx.active_item_ids)}
    drum_items = [
        iid
        for iid in ctx.active_item_ids
        if ctx.nodes[iid].spec.drum_resource_id == drum_id
        and ((ctx.nodes[iid].spec.business_track == "CUSTOM_HIGH_REL") == (stream == "CUSTOM"))
    ]
    if not drum_items:
        return 1.0, 0.7

    unbuffered_stds: list[float] = []
    for pid in drum_items:
        for edge in ctx.children_map[pid]:
            cid = edge.child_item_id
            if x_vec[idx_of[cid]] == 0:
                lt = ctx.dataset.lt_params[cid]
                spread = max(1.0, (lt.mfg_or_sup_lt_p90 - lt.mfg_or_sup_lt_p50) / 1.28)
                unbuffered_stds.append(spread)

    if not unbuffered_stds:
        # 上游均已设防解耦：来料齐套极稳
        return (1.2 if stream == "BATCH" else 2.0), (0.55 if stream == "BATCH" else 0.85)

    # 未解耦支路引发的来料波动聚合
    leak_std = min(14.0, math.sqrt(sum(s ** 2 for s in unbuffered_stds)) * 0.35)
    return (1.2 + leak_std), (1.35 if stream == "BATCH" else 1.55)


def simulate_ait_drum_des(
    ctx: ScenarioContext,
    x_vec: np.ndarray,
    n_replications: int = 20,
    warmup_days: float = 90.0,
    eval_days: float = 365.0,
    batch_timeout_days: float = 4.5,
    seed: int = 777,
) -> dict[tuple[str, str], DesDrumMetrics]:
    """逐日连续事件离散仿真器：模拟拼罐凑批超时、连续不可中断锁定、定制返工优先插队与可用率窗口。"""
    rng = np.random.default_rng(seed)
    results: dict[tuple[str, str], DesDrumMetrics] = {}
    scen = ctx.scenario_name
    total_sim_days = warmup_days + eval_days

    for rid, drum in ctx.dataset.drum_resources.items():
        batch_units_yr = 0.0
        custom_units_yr = 0.0
        for iid in ctx.active_item_ids:
            node = ctx.nodes[iid]
            if node.spec.drum_resource_id != rid:
                continue
            ann_qty = node.fdu * 365.0
            if node.spec.business_track == "CUSTOM_HIGH_REL":
                custom_units_yr += ann_qty
            else:
                batch_units_yr += ann_qty

        if batch_units_yr <= 1e-9 and custom_units_yr <= 1e-9:
            continue

        if scen == "B2":
            configs = []
            if batch_units_yr > 1e-9:
                configs.append(("BATCH", drum.units_count_scen_B2_batch, batch_units_yr, 0.0))
            if custom_units_yr > 1e-9:
                configs.append(("CUSTOM", drum.units_count_scen_B2_custom, 0.0, custom_units_yr))
        elif scen == "A":
            configs = [("BATCH", drum.units_count_scen_A, batch_units_yr, 0.0)]
        else:
            u_cnt = drum.units_count_scen_B1 if scen == "B1" else drum.units_count_scen_A
            configs = [("MIXED", u_cnt, batch_units_yr, custom_units_yr)]

        avail_ratio = min(1.0, drum.avail_days_per_year / 365.0)
        jitter_b, _ = _estimate_upstream_arrival_jitter(ctx, x_vec, rid, "BATCH")
        jitter_c, _ = _estimate_upstream_arrival_jitter(ctx, x_vec, rid, "CUSTOM")

        for stream_lbl, u_cnt, b_yr, c_yr in configs:
            if u_cnt <= 1e-9 or (b_yr <= 1e-9 and c_yr <= 1e-9):
                continue

            # 并行设备物理台数及外协/维保有效工作占比
            n_servers = max(1, int(math.ceil(u_cnt)))
            eff_avail = avail_ratio * (u_cnt / n_servers)

            waits_batch: list[float] = []
            waits_custom: list[float] = []
            bwait_batch: list[float] = []
            cwait_batch: list[float] = []
            cwait_custom: list[float] = []
            interarrivals_b: list[float] = []
            interarrivals_c: list[float] = []
            busy_time_eval = 0.0
            runs_eval_b = 0
            runs_eval_c = 0

            for _ in range(n_replications):
                # 生成该复现周期内全部离散到达事件
                # 批产：按月度发射波次（每30天一波）并在波次装配窗口内离散到达
                events: list[tuple[float, str, int]] = []  # (time, 'ARR_B'|'ARR_C'|'REL_REWORK'|'BATCH_TIMEOUT', seq)
                seq_counter = 0

                if b_yr > 1e-9:
                    n_waves = max(1, int(round(total_sim_days / 30.0)))
                    per_wave = b_yr * (total_sim_days / 365.0) / n_waves
                    # 用整数波动分配波次数量
                    wave_start_times = np.arange(0.0, total_sim_days, 30.0)
                    arr_times_b = []
                    for wt in wave_start_times:
                        cnt = int(rng.poisson(max(0.1, per_wave)))
                        for _j in range(cnt):
                            # 在波次装配窗 [0, 12天] 均匀投料 + 上游未缓冲抖动
                            t_a = wt + rng.uniform(0.0, 12.0) + rng.normal(0.0, jitter_b)
                            if 0.0 <= t_a < total_sim_days:
                                arr_times_b.append(t_a)
                    arr_times_b.sort()
                    for k_i in range(1, len(arr_times_b)):
                        if arr_times_b[k_i] >= warmup_days:
                            interarrivals_b.append(arr_times_b[k_i] - arr_times_b[k_i - 1])
                    for t_a in arr_times_b:
                        seq_counter += 1
                        events.append((t_a, "ARR_B", seq_counter))

                if c_yr > 1e-9:
                    # 定制：稀疏离散波次到达（Poisson/Gamma 间隔）
                    mean_iat_c = 365.0 / max(0.5, c_yr)
                    t_c = rng.uniform(5.0, min(40.0, mean_iat_c))
                    arr_times_c = []
                    while t_c < total_sim_days:
                        arr_times_c.append(t_c)
                        t_c += rng.gamma(2.0, mean_iat_c / 2.0) + rng.normal(0.0, jitter_c * 0.4)
                    arr_times_c.sort()
                    for k_i in range(1, len(arr_times_c)):
                        if arr_times_c[k_i] >= warmup_days:
                            interarrivals_c.append(arr_times_c[k_i] - arr_times_c[k_i - 1])
                    for t_a in arr_times_c:
                        seq_counter += 1
                        events.append((t_a, "ARR_C", seq_counter))

                # 添加模拟周期内的可用率/外协阻断窗口维护事件（仅当 eff_avail < 0.99）
                # 我们采用随机可用槽映射：将不可用时间均摊为每炉的等效外部槽延展 factor = 1 / eff_avail，同时若 u_cnt < 1 添加外协预约空窗
                heapq.heapify(events)

                server_free_at = [0.0] * n_servers
                batch_staging: list[float] = []  # 到达时刻列表
                ready_queue: list[tuple[int, float, str, int, bool, float]] = []
                # 元素: (priority: 0=返工高优,1=普通; t_ready; stream; batch_size; is_rework; t_first_arr)
                ready_seq = 0
                timeout_scheduled_for: Optional[float] = None

                def sample_service(st_type: str) -> float:
                    if st_type == "BATCH":
                        m_s, sd_s = drum.batch_run_days_mean, drum.batch_run_days_std
                    else:
                        m_s, sd_s = drum.custom_run_days_mean, drum.custom_run_days_std
                    var_s = sd_s ** 2
                    k_g = (m_s ** 2) / max(1e-6, var_s)
                    th_g = var_s / max(1e-6, m_s)
                    raw_d = float(rng.gamma(k_g, th_g))
                    # 将年维护休止折算入等效设备占用节拍
                    return raw_d / max(0.1, eff_avail)

                def try_dispatch(t_now: float):
                    nonlocal busy_time_eval, runs_eval_b, runs_eval_c, seq_counter
                    while ready_queue:
                        free_srv = min(range(n_servers), key=lambda s: server_free_at[s])
                        if server_free_at[free_srv] > t_now + 1e-9:
                            break
                        _, t_rdy, st_type, b_sz, is_rew, t_arr_orig = heapq.heappop(ready_queue)
                        t_start = max(t_now, server_free_at[free_srv])
                        dur = sample_service(st_type)
                        # 外协共享档期额外随机排队等待（仅当 u_cnt < 0.99）
                        ext_slot_wait = rng.uniform(0.0, (1.0 - min(1.0, u_cnt)) * drum.custom_run_days_mean) if u_cnt < 0.99 else 0.0
                        t_end = t_start + dur + ext_slot_wait
                        server_free_at[free_srv] = t_end

                        if warmup_days <= t_start < total_sim_days:
                            busy_time_eval += min(t_end, total_sim_days) - t_start
                            cw = t_start - t_rdy + ext_slot_wait
                            bw = max(0.0, t_rdy - t_arr_orig) if not is_rew else 0.0
                            if st_type == "BATCH":
                                runs_eval_b += 1
                                for _ in range(b_sz):
                                    bwait_batch.append(bw)
                                    cwait_batch.append(cw)
                                    waits_batch.append(bw + cw)
                            else:
                                runs_eval_c += 1
                                cwait_custom.append(cw)
                                waits_custom.append(cw)

                        # 判断试验一次通过与否，若失败则离罐维修后高优重入
                        fpy = drum.batch_fpy if st_type == "BATCH" else drum.custom_fpy
                        if rng.random() > fpy:
                            repair_days = rng.uniform(6.0, 14.0) if st_type == "BATCH" else rng.uniform(10.0, 22.0)
                            seq_counter += 1
                            heapq.heappush(events, (t_end + repair_days, f"REWORK_{st_type}_{b_sz}", seq_counter))
                        # 调度空闲释放唤醒
                        seq_counter += 1
                        heapq.heappush(events, (t_end, "SRV_FREE", seq_counter))

                while events:
                    t_ev, ev_type, _ = heapq.heappop(events)
                    if t_ev > total_sim_days + 30.0:
                        break

                    if ev_type == "ARR_B":
                        batch_staging.append(t_ev)
                        if len(batch_staging) >= drum.batch_capacity_units:
                            take = batch_staging[: drum.batch_capacity_units]
                            batch_staging = batch_staging[drum.batch_capacity_units :]
                            ready_seq += 1
                            mean_arr = float(np.mean(take))
                            heapq.heappush(ready_queue, (1, t_ev, "BATCH", len(take), False, mean_arr))
                            timeout_scheduled_for = None
                            if batch_staging:
                                to_t = batch_staging[0] + batch_timeout_days
                                timeout_scheduled_for = to_t
                                seq_counter += 1
                                heapq.heappush(events, (to_t, "BATCH_TIMEOUT", seq_counter))
                        elif timeout_scheduled_for is None:
                            to_t = batch_staging[0] + batch_timeout_days
                            timeout_scheduled_for = to_t
                            seq_counter += 1
                            heapq.heappush(events, (to_t, "BATCH_TIMEOUT", seq_counter))

                    elif ev_type == "BATCH_TIMEOUT":
                        if batch_staging and (t_ev - batch_staging[0] >= batch_timeout_days - 1e-6):
                            take = list(batch_staging)
                            batch_staging.clear()
                            timeout_scheduled_for = None
                            ready_seq += 1
                            mean_arr = float(np.mean(take))
                            heapq.heappush(ready_queue, (1, t_ev, "BATCH", len(take), False, mean_arr))

                    elif ev_type == "ARR_C":
                        ready_seq += 1
                        heapq.heappush(ready_queue, (1, t_ev, "CUSTOM", 1, False, t_ev))

                    elif ev_type.startswith("REWORK_"):
                        _, st_r, b_r = ev_type.split("_")
                        # 混线时定制返工抢占优先权最高 (prio=0)，批产返工次优 (prio=0)
                        prio = 0
                        ready_seq += 1
                        heapq.heappush(ready_queue, (prio, t_ev, st_r, int(b_r), True, t_ev))

                    try_dispatch(t_ev)

            emp_rho = busy_time_eval / (n_replications * eval_days * n_servers)
            targets = []
            if b_yr > 1e-9:
                targets.append(("BATCH", waits_batch, bwait_batch, cwait_batch, runs_eval_b, interarrivals_b))
            if c_yr > 1e-9:
                targets.append(("CUSTOM", waits_custom, [0.0], cwait_custom, runs_eval_c, interarrivals_c))
            for kt, tot_w, bw_l, cw_l, r_cnt, iat_l in targets:
                arr_w = np.array(tot_w if tot_w else [0.0], dtype=float)
                if len(iat_l) >= 3 and np.mean(iat_l) > 1e-6:
                    ca2_emp = float(np.var(iat_l) / (np.mean(iat_l) ** 2))
                else:
                    ca2_emp = 1.0
                results[(rid, kt)] = DesDrumMetrics(
                    drum_id=rid,
                    stream=kt,
                    simulated_runs=r_cnt,
                    empirical_utilization=emp_rho,
                    empirical_ca2=ca2_emp,
                    mean_batching_wait_days=float(np.mean(bw_l)) if bw_l else 0.0,
                    mean_chamber_wait_days=float(np.mean(cw_l)) if cw_l else 0.0,
                    mean_total_wait_days=float(np.mean(arr_w)),
                    p90_total_wait_days=float(np.quantile(arr_w, 0.90)),
                    wait_samples=arr_w,
                )

    return results


def run_smilp_des_closed_loop(
    ctx: ScenarioContext,
    n_train_pool: int = 800,
    solver: str = "gurobi",
    max_outer_iters: int = 3,
    beta_damp: float = 0.60,
    abs_tol_days: float = 1.5,
    rel_tol: float = 0.10,
    seed: int = 42,
    radhard_lt_multiplier: float = 1.0,
    custom_tvac_extra_rework_days: float = 0.0,
    k_max_override: Optional[int] = None,
    lambda_scale: float = 1.0,
) -> tuple[OptimizationResult, ScenarioPool, dict[tuple[str, str], DesDrumMetrics], list[DesCalibrationStep]]:
    """执行 SMILP ↔ 365 天 DES 外层阻尼反向校准闭环直至排队延迟收敛。"""
    pool = generate_scenario_pool(
        ctx,
        n_scenarios=n_train_pool,
        seed=seed,
        radhard_lt_multiplier=radhard_lt_multiplier,
        custom_tvac_extra_rework_days=custom_tvac_extra_rework_days,
    )
    history: list[DesCalibrationStep] = []
    final_res: Optional[OptimizationResult] = None
    final_des: dict[tuple[str, str], DesDrumMetrics] = {}

    for outer_it in range(max_outer_iters + 1):
        res = solve_scenario(
            ctx, pool, solver=solver, k_max_override=k_max_override, lambda_scale=lambda_scale
        )

        des_metrics = simulate_ait_drum_des(ctx, res.x_vec, seed=seed + 500 + outer_it)
        final_res = res
        final_des = des_metrics

        all_converged = True
        for key, dm in des_metrics.items():
            if key not in pool.queue_wait_draws:
                continue
            model_p90 = float(np.quantile(pool.queue_wait_draws[key], 0.90))
            des_p90 = dm.p90_total_wait_days
            abs_d = abs(des_p90 - model_p90)
            rel_d = abs_d / max(des_p90, 1.0)
            conv = (abs_d <= abs_tol_days) or (rel_d <= rel_tol)
            if not conv:
                all_converged = False
            history.append(
                DesCalibrationStep(
                    outer_iter=outer_it,
                    drum_id=key[0],
                    stream=key[1],
                    model_p90_wait=model_p90,
                    des_p90_wait=des_p90,
                    abs_diff=abs_d,
                    rel_diff=rel_d,
                    converged=conv,
                )
            )

        if all_converged or outer_it == max_outer_iters:
            break

        des_waits = {k: v.wait_samples for k, v in des_metrics.items()}
        pool = apply_des_damping_to_pool(pool, ctx, des_waits, beta_damp=beta_damp, seed=seed + 100 + outer_it)

    assert final_res is not None
    return final_res, pool, final_des, history


def run_out_of_sample_validation(
    ctx: ScenarioContext,
    sol: OptimizationResult,
    des_metrics: dict[tuple[str, str], DesDrumMetrics],
    n_test: int = 2000,
    seed: int = 9999,
    radhard_lt_multiplier: float = 1.0,
    custom_tvac_extra_rework_days: float = 0.0,
) -> OutOfSampleReport:
    """使用独立于优化与校准集的 2,000 个全新随机场景做样本外盲测，并对比现状基线方案。"""
    des_wait_override = {k: v.wait_samples for k, v in des_metrics.items()}
    test_pool = generate_scenario_pool(
        ctx,
        n_scenarios=n_test,
        seed=seed,
        des_wait_override=des_wait_override,
        radhard_lt_multiplier=radhard_lt_multiplier,
        custom_tvac_extra_rework_days=custom_tvac_extra_rework_days,
    )

    u_test, d_test = evaluate_dag_vectorized(ctx, test_pool, sol.x_vec)
    idx_of = {iid: i for i, iid in enumerate(ctx.active_item_ids)}
    policy = ctx.dataset.policy
    default_alpha_b = float(policy["default_alpha_batch"])
    default_alpha_c = float(policy["default_alpha_custom"])

    mto_ontime: dict[str, float] = {}
    mto_cvar: dict[str, float] = {}
    mto_p90: dict[str, float] = {}
    mto_mean: dict[str, float] = {}
    for fid in ctx.active_mto_ids:
        col = idx_of[fid]
        plan = ctx.dataset.fg_plans[fid]
        alpha_k = plan.target_confidence_alpha if plan.target_confidence_alpha is not None else (
            default_alpha_c if plan.business_track == "CUSTOM_HIGH_REL" else default_alpha_b
        )
        vals = u_test[:, col]
        mto_ontime[fid] = float(np.mean(vals <= plan.ctt_days))
        mto_cvar[fid] = weighted_cvar(vals, test_pool.weights, alpha_k)
        mto_p90[fid] = float(np.quantile(vals, 0.90))
        mto_mean[fid] = float(np.mean(vals))

    buf_fdr: dict[str, float] = {}
    buf_overshoot: dict[str, float] = {}
    for iid in ctx.v_elig:
        si = sol.items[iid]
        if si.x == 1:
            col = idx_of[iid]
            vals = d_test[:, col]
            fdr_v = float(np.mean(vals > si.d_hat_days + 1e-6))
            ov_v = float(np.mean(np.maximum(0.0, vals - si.d_hat_days)))
            buf_fdr[iid] = fdr_v
            buf_overshoot[iid] = ov_v

    avg_fdr = float(np.mean(list(buf_fdr.values()))) if buf_fdr else 0.0

    # 核算“现状基线方案（is_current_buffered == 1）”的直接资金与年化持有成本
    x_base = np.array(
        [1 if (ctx.nodes[iid].spec.is_current_buffered and ctx.nodes[iid].regime != "ZERO_STOCK_ETO") else 0 for iid in ctx.active_item_ids],
        dtype=int,
    )
    # 若现状基线一个都没标，默认按全原料设库估算
    if np.sum(x_base) == 0:
        x_base = np.array(
            [1 if (ctx.nodes[iid].spec.item_type == "RAW" and ctx.nodes[iid].regime != "ZERO_STOCK_ETO") else 0 for iid in ctx.active_item_ids],
            dtype=int,
        )

    u_base, d_base = evaluate_dag_vectorized(ctx, test_pool, x_base)
    base_ontimes = [
        float(np.mean(u_base[:, idx_of[fid]] <= ctx.dataset.fg_plans[fid].ctt_days))
        for fid in ctx.active_mto_ids
    ]
    base_ontime_avg = float(np.mean(base_ontimes)) if base_ontimes else 1.0
    base_cash = 0.0
    base_annual = 0.0
    for col, iid in enumerate(ctx.active_item_ids):
        if x_base[col] == 0:
            continue
        node = ctx.nodes[iid]
        alpha_i = default_alpha_c if node.spec.business_track == "CUSTOM_HIGH_REL" else default_alpha_b
        d_hat_b = weighted_cvar(d_base[:, col], test_pool.weights, alpha_i)
        if node.regime == "FLOW_FDU":
            w_b = node.ltf * d_hat_b
            rz_b = node.fdu * (1.0 + node.vf) * w_b
            gz_b = max(node.net_moq, node.fdu * node.spec.order_cycle_days, node.fdu * w_b)
            if node.q_wave_spike > 0 and (rz_b + node.fdu * d_hat_b + gz_b) < node.q_wave_spike:
                rz_b += node.q_wave_spike - (rz_b + node.fdu * d_hat_b + gz_b)
            aoh_b = rz_b + 0.5 * gz_b
        else:
            aoh_b = max(float(node.q_res_min), math.ceil(node.wave_daily_rate * d_hat_b))

        base_cash += aoh_b * node.direct_material_cost
        retest_ex = max(0.0, aoh_b - node.retest_free_qty)
        base_annual += aoh_b * node.h_base_yr + retest_ex * node.retest_yr_per_unit + node.dpa_delta_yr + node.lambda_yr

    opt_direct_yr = sol.annual_holding_yuan + sol.annual_retest_yuan + sol.annual_dpa_delta_yuan + sol.annual_lambda_yuan
    return OutOfSampleReport(
        n_test_scenarios=n_test,
        mto_ontime_rate=mto_ontime,
        mto_realized_cvar=mto_cvar,
        mto_realized_p90=mto_p90,
        mto_realized_mean=mto_mean,
        buffer_fdr=buf_fdr,
        buffer_overshoot_mean=buf_overshoot,
        avg_buffer_fdr=avg_fdr,
        baseline_aoh_cash_yuan=base_cash,
        baseline_annual_cost_yuan=base_annual,
        baseline_mto_ontime_avg=base_ontime_avg,
        cash_saving_vs_baseline_yuan=base_cash - sol.total_aoh_cash_yuan,
        annual_saving_vs_baseline_yuan=base_annual - opt_direct_yr,
        des_metrics=des_metrics,
    )
