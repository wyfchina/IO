"""排队物理引擎（G/G^b/c 凑批 + Sakasegawa G/G/c）与关联双峰随机场景生成器。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy.special import ndtr
from scipy.stats import gamma as gamma_dist

from src.preprocess import ScenarioContext


@dataclass
class DrumQueueStats:
    """单个 AIT 瓶颈设备在特定情景与队列流上的解析排队统计。"""

    drum_id: str
    stream_label: str  # BATCH / CUSTOM / MIXED
    units_count: float
    rho_raw: float
    rho_effective: float
    is_overloaded: bool
    arrival_rate_units_batch: float
    arrival_rate_units_custom: float
    mean_batch_wait_batch: float
    mean_batch_wait_custom: float
    mean_chamber_wait: float
    p90_total_wait_est: float
    mean_service_days: float
    c_a2: float
    c_s2: float


@dataclass
class ScenarioPool:
    """联合随机提前期场景集（保留组件分解以支持 DES 阻尼反向校准）。"""

    item_ids: list[str]
    weights: np.ndarray  # shape (Omega,)
    t_mat: np.ndarray  # shape (Omega, N_items) 总单层提前期 t_i^(omega)
    t_base_no_queue: np.ndarray  # shape (Omega, N_items) 不含队列等待的采购/工艺/返工部分
    queue_wait_draws: dict[tuple[str, str], np.ndarray]  # (drum_id, 'BATCH'|'CUSTOM') -> shape (Omega,)
    big_m_mat: np.ndarray  # shape (Omega, N_items) 场景紧致无缓冲累计提前期上界 M_i^(omega)
    big_m_bar: np.ndarray  # shape (N_items,) 跨场景最大紧上界 \overline{M}_i
    drum_stats: dict[tuple[str, str], DrumQueueStats]
    parent_strata: Optional[np.ndarray] = None  # 若为分层缩减子集，记录各场景所属簇
    warnings: list[str] = field(default_factory=list)


def _fit_gamma_shape_from_p50_p90(p50: float, p90: float) -> tuple[float, float]:
    ratio = max(1.02, p90 / max(p50, 1e-6))
    # 二分搜索形状参数 k，使 gamma.ppf(0.9, k) / gamma.ppf(0.5, k) == ratio
    lo, hi = 0.5, 200.0
    for _ in range(32):
        mid = 0.5 * (lo + hi)
        r_mid = gamma_dist.ppf(0.90, mid) / gamma_dist.ppf(0.50, mid)
        if r_mid > ratio:
            lo = mid
        else:
            hi = mid
    k = 0.5 * (lo + hi)
    scale = p50 / gamma_dist.ppf(0.50, k)
    return float(k), float(scale)


def _sample_base_duration(u: np.ndarray, p50: float, p90: float, dist_type: str) -> np.ndarray:
    p50 = max(0.05, p50)
    p90 = max(p50 * 1.02, p90)
    u_clipped = np.clip(u, 1e-4, 1.0 - 1e-4)

    if dist_type == "GAMMA":
        k, scale = _fit_gamma_shape_from_p50_p90(p50, p90)
        return np.maximum(0.05, gamma_dist.ppf(u_clipped, k, scale=scale))

    if dist_type == "TRIANGULAR":
        # 对称左边界 + 校准右边界拟合 p90
        low = max(0.05, 0.72 * p50)
        mode = p50
        # 近似右端，使 P(X <= p90) ≈ 0.90
        high = max(mode + 0.1, p90 + (p90 - mode) * 0.45)
        fc = (mode - low) / (high - low)
        left_mask = u_clipped < fc
        out = np.empty_like(u_clipped)
        out[left_mask] = low + np.sqrt(u_clipped[left_mask] * (high - low) * (mode - low))
        out[~left_mask] = high - np.sqrt((1.0 - u_clipped[~left_mask]) * (high - low) * (high - mode))
        return np.maximum(0.05, out)

    # 默认 LOGNORMAL：严格匹配 p50 与 p90
    z90 = 1.2815515655446004
    sigma = max(0.02, math.log(p90 / p50) / z90)
    mu = math.log(p50)
    # 使用标准正态逆变换的近似或 scipy.stats.norm.ppf
    from scipy.stats import norm

    z = norm.ppf(u_clipped)
    return np.maximum(0.05, np.exp(mu + sigma * z))


def _gamma_draws_from_mean_cv2(rng: np.random.Generator, mean: float, cv2: float, size: int) -> np.ndarray:
    if mean <= 1e-6:
        return np.zeros(size, dtype=float)
    cv2 = max(0.05, cv2)
    shape = 1.0 / cv2
    scale = mean / shape
    return rng.gamma(shape, scale, size=size)


def compute_drum_queue_stats(
    ctx: ScenarioContext,
    c_a2_override: Optional[dict[tuple[str, str], float]] = None,
    batch_fill_ratio: float = 0.95,
    max_batch_wait_timeout: float = 4.5,
) -> tuple[dict[tuple[str, str], DrumQueueStats], list[str]]:
    """按 G/G^b/c 凑批 + Sakasegawa G/G/c 公式核算每个情景下各 AIT 瓶颈设备的排队状态。"""
    warnings: list[str] = []
    stats: dict[tuple[str, str], DrumQueueStats] = {}
    scen = ctx.scenario_name

    for rid, drum in ctx.dataset.drum_resources.items():
        # 按业务流统计到达率（折算到设备年有效工作日 avail_days_per_year）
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

        avail = drum.avail_days_per_year
        lam_b = batch_units_yr / avail  # 批产件/有效天
        lam_c = custom_units_yr / avail  # 定制件/有效天

        # 计入返工重入后的等效单件到达率
        tilde_lam_b = lam_b / drum.batch_fpy if lam_b > 0 else 0.0
        tilde_lam_c = lam_c / drum.custom_fpy if lam_c > 0 else 0.0

        b_eff = max(1.0, drum.batch_capacity_units * batch_fill_ratio) if drum.batch_capacity_units > 1 else 1.0
        c_eff_cap = max(1.0, float(drum.custom_capacity_units))

        if scen == "B2":
            # 绿道(批产)与蓝道(定制)完全物理/外协隔离，分别作为独立队列求解
            streams = []
            if tilde_lam_b > 1e-9:
                streams.append(("BATCH", drum.units_count_scen_B2_batch, tilde_lam_b, 0.0))
            if tilde_lam_c > 1e-9:
                streams.append(("CUSTOM", drum.units_count_scen_B2_custom, 0.0, tilde_lam_c))
        elif scen == "A":
            streams = [("BATCH", drum.units_count_scen_A, tilde_lam_b, 0.0)]
        else:
            # 情景 B1 或 GENERIC：混线共享瓶颈
            u_cnt = drum.units_count_scen_B1 if scen == "B1" else drum.units_count_scen_A
            streams = [("MIXED", u_cnt, tilde_lam_b, tilde_lam_c)]

        for stream_lbl, u_cnt, tl_b, tl_c in streams:
            if u_cnt <= 1e-9 or (tl_b <= 1e-9 and tl_c <= 1e-9):
                continue

            cap_b = b_eff if tl_b > 0 else 1.0
            run_rate_b = tl_b / cap_b
            run_rate_c = tl_c / c_eff_cap
            tot_run_rate = run_rate_b + run_rate_c

            w_b_frac = run_rate_b / tot_run_rate
            w_c_frac = run_rate_c / tot_run_rate

            s_b = drum.batch_run_days_mean
            s_c = drum.custom_run_days_mean
            sig_b = drum.batch_run_days_std
            sig_c = drum.custom_run_days_std

            rho_raw = (run_rate_b * s_b + run_rate_c * s_c) / u_cnt
            overloaded = rho_raw >= 0.96
            rho_eff = min(rho_raw, 0.959)
            if overloaded:
                warnings.append(
                    f"[{scen}] 瓶颈设备 {rid}({stream_lbl}) 有效负荷率达 {rho_raw:.1%} (>=96%)，进入排队发散区！"
                )

            s_bar = w_b_frac * s_b + w_c_frac * s_c
            e_s2 = w_b_frac * (sig_b ** 2 + s_b ** 2) + w_c_frac * (sig_c ** 2 + s_c ** 2)
            var_s = max(0.0, e_s2 - s_bar ** 2)
            c_s2 = var_s / max(1e-9, s_bar ** 2)

            # 到达变异系数：批产独立稳态低波动，混线+返工波动显著增大
            if c_a2_override and (rid, stream_lbl) in c_a2_override:
                c_a2 = c_a2_override[(rid, stream_lbl)]
            elif stream_lbl == "MIXED":
                c_a2 = 1.25
            elif stream_lbl == "CUSTOM":
                c_a2 = 1.15
            else:
                c_a2 = 0.70

            c_servers = max(1.0, u_cnt)
            preempt = drum.mixed_preempt_factor if (stream_lbl == "MIXED" and tl_c > 0 and tl_b > 0) else 1.0
            exp_p = math.sqrt(2.0 * (c_servers + 1.0)) - 1.0
            congestion_term = (rho_eff ** exp_p) / (c_servers * max(1e-6, 1.0 - rho_eff))
            w_chamber = preempt * congestion_term * (0.5 * (c_a2 + c_s2)) * s_bar

            # 外协部分租用折算（如 0.6 台外协罐存在非本地档期空窗等待）
            if u_cnt < 0.99:
                w_chamber += (1.0 - u_cnt) * 0.5 * s_bar

            # 凑批等待时间（受实际拼罐超时上限约束）
            w_batch_b = min(max_batch_wait_timeout, (cap_b - 1.0) / (2.0 * tl_b)) if (tl_b > 0 and cap_b > 1.0) else 0.0
            w_batch_c = 0.0

            mean_total = w_chamber + (w_b_frac * w_batch_b + w_c_frac * w_batch_c)
            p90_est = mean_total * (1.0 + 1.28 * math.sqrt(max(0.25, c_s2 + 0.5)))

            # 将统计写入实际有流量到达的 (rid, 'BATCH') / (rid, 'CUSTOM') 键
            key_targets = []
            if tl_b > 1e-9:
                key_targets.append("BATCH")
            if tl_c > 1e-9:
                key_targets.append("CUSTOM")
            for kt in key_targets:
                wb_show = w_batch_b if kt == "BATCH" else w_batch_c
                # 混线时高优定制返工插队主要挤压批产正常订单等待，定制本身受优先调度略少等
                wc_show = w_chamber * (1.08 if (stream_lbl == "MIXED" and kt == "BATCH") else (0.78 if stream_lbl == "MIXED" else 1.0))
                stats[(rid, kt)] = DrumQueueStats(
                    drum_id=rid,
                    stream_label=stream_lbl,
                    units_count=u_cnt,
                    rho_raw=rho_raw,
                    rho_effective=rho_eff,
                    is_overloaded=overloaded,
                    arrival_rate_units_batch=tl_b,
                    arrival_rate_units_custom=tl_c,
                    mean_batch_wait_batch=w_batch_b,
                    mean_batch_wait_custom=w_batch_c,
                    mean_chamber_wait=wc_show,
                    p90_total_wait_est=(wb_show + wc_show) * 1.85,
                    mean_service_days=s_bar,
                    c_a2=c_a2,
                    c_s2=c_s2,
                )

    return stats, warnings


def compute_tight_big_m(
    item_ids: list[str],
    children_idx: list[list[int]],
    t_mat: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """按拓扑序向量化预计算每个场景下的紧致无缓冲累计提前期上界 M_i^(omega) 与跨场景最大值。"""
    n_scen, n_items = t_mat.shape
    big_m = np.zeros((n_scen, n_items), dtype=float)
    for idx in range(n_items):
        ch = children_idx[idx]
        if not ch:
            big_m[:, idx] = t_mat[:, idx]
        else:
            max_ch = np.max(big_m[:, ch], axis=1)
            big_m[:, idx] = t_mat[:, idx] + max_ch
    m_bar = np.max(big_m, axis=0)
    return big_m, m_bar


def generate_scenario_pool(
    ctx: ScenarioContext,
    n_scenarios: int = 1000,
    seed: int = 42,
    c_a2_override: Optional[dict[tuple[str, str], float]] = None,
    des_wait_override: Optional[dict[tuple[str, str], np.ndarray]] = None,
    radhard_lt_multiplier: float = 1.0,
    custom_tvac_extra_rework_days: float = 0.0,
) -> ScenarioPool:
    """生成带供应商/产线联动、双峰拒收返工跳跃及 G/G^b/c 排队等待的联合随机场景池。"""
    rng = np.random.default_rng(seed)
    item_ids = ctx.active_item_ids
    n_items = len(item_ids)
    idx_of = {iid: i for i, iid in enumerate(item_ids)}
    children_idx = [[idx_of[e.child_item_id] for e in ctx.children_map[iid]] for iid in item_ids]

    drum_stats, warnings = compute_drum_queue_stats(ctx, c_a2_override=c_a2_override)

    # 1. 按 supplier_or_line_group 抽取共享正态联动冲击
    groups = sorted({ctx.nodes[iid].spec.supplier_or_line_group for iid in item_ids})
    shared_z = {g: rng.standard_normal(n_scenarios) for g in groups}

    t_base = np.zeros((n_scenarios, n_items), dtype=float)
    for col, iid in enumerate(item_ids):
        spec = ctx.nodes[iid].spec
        lt = ctx.dataset.lt_params[iid]

        rho = lt.supplier_corr_rho
        z_g = shared_z[spec.supplier_or_line_group]
        z_i = rng.standard_normal(n_scenarios)
        z_comb = math.sqrt(rho) * z_g + math.sqrt(max(0.0, 1.0 - rho)) * z_i
        u = ndtr(z_comb)

        # 宇航抗辐射芯片交期倍增压测（黑天鹅 2）
        lt_mult = radhard_lt_multiplier if (spec.quality_grade == "SPACE_RADHARD" and spec.item_type == "RAW") else 1.0

        p50_core = lt.mfg_or_sup_lt_p50 * lt_mult
        p90_core = lt.mfg_or_sup_lt_p90 * lt_mult
        core_dur = _sample_base_duration(u, p50_core, p90_core, lt.dist_type)

        admin_dur = lt.admin_license_lt_p50 * lt_mult * rng.uniform(0.85, 1.25, size=n_scenarios) if lt.admin_license_lt_p50 > 0 else 0.0
        screen_dur = lt.dpa_screening_lt_p50 * rng.uniform(0.85, 1.25, size=n_scenarios) if lt.dpa_screening_lt_p50 > 0 else 0.0

        # 双峰拒收 / 试验失败返工跳跃
        jump_prob = lt.batch_reject_or_rework_prob
        if custom_tvac_extra_rework_days > 0 and spec.drum_resource_id == "DRUM_TVAC" and spec.business_track == "CUSTOM_HIGH_REL":
            # 黑天鹅 2：定制星热真空连续 2 次返工（叠加高发额外返工天数）
            jump_prob = min(0.95, max(jump_prob, 0.70))
            j_min = lt.jump_extra_lt_min_days + custom_tvac_extra_rework_days * 0.65
            j_max = lt.jump_extra_lt_max_days + custom_tvac_extra_rework_days
        else:
            j_min = lt.jump_extra_lt_min_days
            j_max = lt.jump_extra_lt_max_days

        if jump_prob > 0 and j_max > 0:
            is_jump = rng.random(n_scenarios) < jump_prob
            jump_dur = np.where(is_jump, rng.uniform(j_min, max(j_min, j_max), size=n_scenarios), 0.0)
        else:
            jump_dur = 0.0

        t_base[:, col] = np.maximum(0.2, admin_dur + core_dur + screen_dur + jump_dur)

    # 2. 为每个活跃 (drum_id, stream) 抽取排队 + 凑批等待时长（若提供 DES 阻尼覆盖则优先使用）
    queue_wait_draws: dict[tuple[str, str], np.ndarray] = {}
    for key, ds in drum_stats.items():
        if des_wait_override and key in des_wait_override:
            arr = des_wait_override[key]
            if len(arr) == n_scenarios:
                queue_wait_draws[key] = np.maximum(0.0, arr.copy())
                continue
            # 从经验 DES 分布按随机抽样对齐当前 n_scenarios
            idx_sample = rng.integers(0, len(arr), size=n_scenarios)
            queue_wait_draws[key] = np.maximum(0.0, arr[idx_sample])
        else:
            stream = key[1]
            w_batch_mean = ds.mean_batch_wait_batch if stream == "BATCH" else ds.mean_batch_wait_custom
            wb_draw = _gamma_draws_from_mean_cv2(rng, w_batch_mean, 0.45, n_scenarios)
            wc_cv2 = max(0.50, 0.8 * ds.c_s2 + 0.65)
            wc_draw = _gamma_draws_from_mean_cv2(rng, ds.mean_chamber_wait, wc_cv2, n_scenarios)
            queue_wait_draws[key] = wb_draw + wc_draw

    t_mat = t_base.copy()
    for col, iid in enumerate(item_ids):
        spec = ctx.nodes[iid].spec
        if spec.drum_resource_id:
            stream = "CUSTOM" if spec.business_track == "CUSTOM_HIGH_REL" else "BATCH"
            key = (spec.drum_resource_id, stream)
            if key in queue_wait_draws:
                t_mat[:, col] += queue_wait_draws[key]

    big_m_mat, big_m_bar = compute_tight_big_m(item_ids, children_idx, t_mat)
    weights = np.full(n_scenarios, 1.0 / n_scenarios, dtype=float)

    return ScenarioPool(
        item_ids=item_ids,
        weights=weights,
        t_mat=t_mat,
        t_base_no_queue=t_base,
        queue_wait_draws=queue_wait_draws,
        big_m_mat=big_m_mat,
        big_m_bar=big_m_bar,
        drum_stats=drum_stats,
        warnings=warnings,
    )


def apply_des_damping_to_pool(
    pool: ScenarioPool,
    ctx: ScenarioContext,
    des_empirical_waits: dict[tuple[str, str], np.ndarray],
    beta_damp: float = 0.60,
    seed: int = 123,
) -> ScenarioPool:
    """保持基础 t_base 不变（CRN），用阻尼权重将 DES 经验排队分布回写至场景池并重算紧致 Big-M。"""
    rng = np.random.default_rng(seed)
    n_scen = pool.t_mat.shape[0]
    new_waits: dict[tuple[str, str], np.ndarray] = {}

    for key, old_w in pool.queue_wait_draws.items():
        if key in des_empirical_waits and len(des_empirical_waits[key]) > 0:
            emp = np.sort(des_empirical_waits[key])
            # 秩保持分位数映射（Rank-preserving quantile coupling），避免引入额外随机噪音
            ranks = np.argsort(np.argsort(old_w))
            q_idx = np.clip((ranks * (len(emp) - 1)) // max(1, n_scen - 1), 0, len(emp) - 1)
            des_matched = emp[q_idx]
            new_waits[key] = np.maximum(0.0, (1.0 - beta_damp) * old_w + beta_damp * des_matched)
        else:
            new_waits[key] = old_w.copy()

    idx_of = {iid: i for i, iid in enumerate(pool.item_ids)}
    children_idx = [[idx_of[e.child_item_id] for e in ctx.children_map[iid]] for iid in pool.item_ids]

    new_t_mat = pool.t_base_no_queue.copy()
    for col, iid in enumerate(pool.item_ids):
        spec = ctx.nodes[iid].spec
        if spec.drum_resource_id:
            stream = "CUSTOM" if spec.business_track == "CUSTOM_HIGH_REL" else "BATCH"
            key = (spec.drum_resource_id, stream)
            if key in new_waits:
                new_t_mat[:, col] += new_waits[key]

    big_m_mat, big_m_bar = compute_tight_big_m(pool.item_ids, children_idx, new_t_mat)
    return ScenarioPool(
        item_ids=pool.item_ids,
        weights=pool.weights.copy(),
        t_mat=new_t_mat,
        t_base_no_queue=pool.t_base_no_queue,
        queue_wait_draws=new_waits,
        big_m_mat=big_m_mat,
        big_m_bar=big_m_bar,
        drum_stats=pool.drum_stats,
        parent_strata=pool.parent_strata,
        warnings=list(pool.warnings),
    )


def evaluate_dag_vectorized(
    ctx: ScenarioContext,
    pool: ScenarioPool,
    x_vec: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """固定二进制缓冲开关 x_vec，毫秒级完成全量场景 DAG 前向递推，返回 (u_mat, d_mat)。"""
    n_scen, n_items = pool.t_mat.shape
    idx_of = {iid: i for i, iid in enumerate(pool.item_ids)}
    children_idx = [[idx_of[e.child_item_id] for e in ctx.children_map[iid]] for iid in pool.item_ids]

    u_mat = np.zeros((n_scen, n_items), dtype=float)
    d_mat = np.zeros((n_scen, n_items), dtype=float)
    for col in range(n_items):
        ch = children_idx[col]
        if not ch:
            l_val = pool.t_mat[:, col]
        else:
            max_u = np.max(u_mat[:, ch], axis=1)
            l_val = pool.t_mat[:, col] + max_u
        if x_vec[col] > 0.5:
            d_mat[:, col] = l_val
        else:
            u_mat[:, col] = l_val
    return u_mat, d_mat


def weighted_cvar(values: np.ndarray, weights: np.ndarray, alpha: float) -> float:
    """精确计算离散加权分布的上尾 CVaR（尾部均值）。"""
    if len(values) == 0:
        return 0.0
    tail_prob = max(1e-6, 1.0 - alpha)
    order = np.argsort(values)[::-1]  # 从大到小排列
    sorted_vals = values[order]
    sorted_w = weights[order]
    cum_w = 0.0
    acc = 0.0
    for v, w in zip(sorted_vals, sorted_w):
        take = min(w, tail_prob - cum_w)
        if take <= 0:
            break
        acc += v * take
        cum_w += take
        if cum_w >= tail_prob - 1e-12:
            break
    return float(acc / max(1e-12, cum_w))


def build_stratified_subpool(full_pool: ScenarioPool, n_strata: int = 40) -> tuple[ScenarioPool, list[np.ndarray]]:
    """按场景全局严重度分层抽样构造无偏加权初始子场景集，并返回每个层在全集中的成员索引。"""
    n_full = full_pool.t_mat.shape[0]
    if n_full <= n_strata:
        strata = [np.array([i]) for i in range(n_full)]
        return full_pool, strata

    # 综合关键节点无缓冲总路径长排序，保证覆盖正常、高分位及尾部跳变场景
    severity = np.max(full_pool.big_m_mat, axis=1) + 0.1 * np.mean(full_pool.t_mat, axis=1)
    sorted_idx = np.argsort(severity)
    chunks = np.array_split(sorted_idx, n_strata)

    rep_indices: list[int] = []
    rep_weights: list[float] = []
    strata_members: list[np.ndarray] = []
    for ch in chunks:
        if len(ch) == 0:
            continue
        # 选各层中位数场景作代表，权重严格等于该层在全集的总概率
        rep = int(ch[len(ch) // 2])
        rep_indices.append(rep)
        rep_weights.append(float(np.sum(full_pool.weights[ch])))
        strata_members.append(ch)

    rep_arr = np.array(rep_indices, dtype=int)
    w_arr = np.array(rep_weights, dtype=float)
    w_arr /= np.sum(w_arr)

    sub_waits = {k: v[rep_arr] for k, v in full_pool.queue_wait_draws.items()}
    sub_pool = ScenarioPool(
        item_ids=full_pool.item_ids,
        weights=w_arr,
        t_mat=full_pool.t_mat[rep_arr],
        t_base_no_queue=full_pool.t_base_no_queue[rep_arr],
        queue_wait_draws=sub_waits,
        big_m_mat=full_pool.big_m_mat[rep_arr],
        big_m_bar=full_pool.big_m_bar,
        drum_stats=full_pool.drum_stats,
        parent_strata=np.arange(len(rep_indices), dtype=int),
        warnings=list(full_pool.warnings),
    )
    return sub_pool, strata_members
