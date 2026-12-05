#!/usr/bin/env python3
"""全量自检入口：运行 tests/test_pollination.py 与练习断言。"""
from __future__ import annotations

import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    test_path = ROOT / "tests" / "test_pollination.py"
    print(f"### 运行独立测试: {test_path}")
    try:
        runpy.run_path(str(test_path), run_name="__main__")
    except SystemExit as exc:
        if exc.code not in (0, None):
            return int(exc.code)

    print("\n### 运行练习断言套件")
    from pollination.practice import main as practice_main
    return practice_main()


if __name__ == "__main__":
    raise SystemExit(main())
