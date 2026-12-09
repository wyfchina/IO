"""商业航天控制系统“双战略方案”量化评估一键运行入口（支持 Gurobi / 自动求解后端）。"""

from __future__ import annotations

import argparse
from pathlib import Path

from src.schema import load_aerospace_dataset
from src.strategy_eval import run_full_dual_strategy_evaluation


def main() -> None:
    parser = argparse.ArgumentParser(description="商业航天控制系统供应链双战略方案量化评估")
    parser.add_argument(
        "--data-dir",
        type=str,
        default=r"c:\AI\DDMRP\assets\aerospace_templates",
        help="商业航天 10 表数据目录",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default=r"c:\AI\DDMRP\output\aerospace_eval",
        help="结果报表与可视化图表输出目录",
    )
    parser.add_argument(
        "--solver",
        type=str,
        default="gurobi",
        choices=["gurobi", "auto", "cplex", "highs"],
        help="MILP 求解器后端（默认 gurobi）",
    )
    parser.add_argument("--train-pool", type=int, default=800, help="优化阶段蒙特卡洛场景池规模")
    parser.add_argument("--test-pool", type=int, default=2000, help="样本外独立盲测场景规模")
    parser.add_argument("--seed", type=int, default=42, help="随机种子")
    args = parser.parse_args()

    dataset = load_aerospace_dataset(args.data_dir)
    res = run_full_dual_strategy_evaluation(
        dataset=dataset,
        output_dir=args.output_dir,
        solver=args.solver,
        n_train_pool=args.train_pool,
        n_test_pool=args.test_pool,
        seed=args.seed,
    )

    print("=== 商业航天控制系统双战略方案量化评估完成 ===")
    print(f"输出目录: {Path(res['output_dir']).resolve()}")
    print("\n--- 表 1：效率归一化财务账 ---")
    print(res["table1"].to_string(index=False))
    print("\n--- 表 2：混线复杂度税拆解 ---")
    print(res["table2"].to_string(index=False))
    print("\n--- 表 3：定制业务增量真实 ROI ---")
    print(res["table3"].to_string(index=False))
    print("\n--- 表 5：双黑天鹅极端压测 ---")
    print(res["table5_stress"].to_string(index=False))


if __name__ == "__main__":
    main()
