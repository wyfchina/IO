"""示例辅助脚本：检查工作区目录结构并输出状态。"""

from pathlib import Path


def main() -> None:
    workspace_root = Path(__file__).resolve().parents[4]
    required_dirs = ["docs", "data", "assets", "output"]

    print(f"工作区根目录: {workspace_root}")
    for name in required_dirs:
        target = workspace_root / name
        status = "OK" if target.is_dir() else "MISSING"
        print(f"[{status}] {name}/")


if __name__ == "__main__":
    main()
