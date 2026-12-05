#!/usr/bin/env python3
"""授粉配对项目的独立图形入口：启动本地 Web 图形工作台并打开浏览器。

用法：
    python3 run_gui.py                 # 默认 127.0.0.1:8765
    python3 run_gui.py --port 9000
    python3 run_gui.py --no-browser    # 只启动服务，不自动开浏览器
"""
from __future__ import annotations

import sys

from pollination.web import serve_forever


def main() -> int:
    port = 8765
    open_browser = True
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] == "--port" and i + 1 < len(args):
            port = int(args[i + 1])
            i += 2
        elif args[i] == "--no-browser":
            open_browser = False
            i += 1
        elif args[i] in ("-h", "--help"):
            print(__doc__)
            return 0
        else:
            print(f"未知参数: {args[i]}", file=sys.stderr)
            return 2
    return serve_forever(port=port, open_browser=open_browser)


if __name__ == "__main__":
    raise SystemExit(main())
