#!/usr/bin/env python3
"""独立参照入口：重算全部场景的参照连线并写出 reference/expected_edges.json。"""
from pollination.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["reference"]))
