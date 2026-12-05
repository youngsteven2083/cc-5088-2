"""命令行入口：运行场景、逐季读数、存取样例、生成独立参照 golden。

用法示例：
    python -m pollination.cli list
    python -m pollination.cli seasons staggered_meadows
    python -m pollination.cli run policy_competition --policy optimal
    python -m pollination.cli seed-samples
    python -m pollination.cli reference
    python -m pollination.cli practice
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .scenarios import BUILTIN_SCENARIOS, SAMPLE_SCENARIO_IDS, get_scenario
from .engine import run_scenario
from .reference import reference_edges, compare_result, audit_result
from .samples import save_sample, SAMPLES_DIR
from .practice import main as practice_main

ROOT = Path(__file__).resolve().parent.parent
REFERENCE_DIR = ROOT / "reference"
GOLDEN_PATH = REFERENCE_DIR / "expected_edges.json"


def _print_edges(result, season_id: str | None = None) -> None:
    for season in result.seasons:
        if season_id and season.season_id != season_id:
            continue
        h = season.habitat
        print(f"\n[季] {season.season_id} {season.season_name}  "
              f"策略={season.policy}  有效时效={season.effective_ttl_days}天  "
              f"栖地={h['name']}")
        print(f"    栖地条件: 温度 {h['temperature_c']}°C / 风 {h['wind_ms']} m/s / "
              f"雨日 {h['rain_days'] or '无'} / 时效覆盖 {h['pollen_ttl_days'] or '场景默认'}")
        for note in season.notes:
            print(f"    · {note}")
        print(f"    统计: {json.dumps(season.stats, ensure_ascii=False)}")
        if not season.edges:
            print("    有效授粉连线: （无）")
        for e in season.edges:
            print(f"    {e.edge_id} 第{e.day}天 {e.pollinator_name}({e.pollinator_id}) "
                  f"{e.donor_plant_name}({e.donor_plant_id}) → "
                  f"{e.recipient_plant_name}({e.recipient_plant_id}) "
                  f"花位#{e.slot_index + 1} | 粉龄{e.pollen_age_days}/{e.ttl_days} "
                  f"| 种子 {e.seed_id} | 访花 {e.visit_id}")


def cmd_list(_args) -> int:
    for sid, sc in BUILTIN_SCENARIOS.items():
        plants = sum(len(s.all_plants()) for s in sc.seasons)
        print(f"{sid:24s} {sc.name}  (季={len(sc.seasons)} 群={len(sc.groups)} 株次={plants} "
              f"默认策略={sc.default_policy})")
    print("\n花期组合（staggered_meadows）:")
    for combo in BUILTIN_SCENARIOS["staggered_meadows"].combos:
        print(f"  - {combo.id}: {combo.name}")
    return 0


def cmd_run(args) -> int:
    sc = get_scenario(args.scenario_id)
    groups = args.groups.split(",") if args.groups else None
    result = run_scenario(sc, policy=args.policy, combo_id=args.combo, group_ids=groups)
    if args.json:
        Path(args.json).write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2),
                                   encoding="utf-8")
        print(f"结果已写入 {args.json}")
    else:
        print(f"场景 {sc.name}（{sc.id}）策略={result.policy} 组合={result.combo_id or '默认'} "
              f"释放群={result.released_group_ids}")
        _print_edges(result, args.season)
        cmp = compare_result(sc, result)
        problems = audit_result(sc, result)
        print(f"\n独立参照核对: {'一致' if cmp['match'] else '不一致'} "
              f"(引擎 {cmp['engine_count']} / 参照 {cmp['reference_count']})")
        print(f"供体追溯审计: {'全部通过' if not problems else problems}")
        if args.trace:
            trace = result.trace_seed(args.trace)
            if trace is None:
                print(f"未找到种子 {args.trace}")
                return 2
            print("\n回查链条:")
            for line in trace["chain"]:
                print("  " + line)
    return 0


def cmd_seasons(args) -> int:
    args.policy = args.policy or "fcfs"
    return cmd_run(args)


def cmd_save_sample(args) -> int:
    sc = get_scenario(args.scenario_id)
    path = save_sample(args.name or sc.name, sc, policy=args.policy, combo_id=args.combo,
                       samples_directory=Path(args.dir) if args.dir else SAMPLES_DIR)
    print(f"独立样例已保存: {path}")
    return 0


def cmd_seed_samples(_args) -> int:
    for sid in SAMPLE_SCENARIO_IDS:
        sc = get_scenario(sid)
        path = save_sample(sc.name, sc)
        print(f" seeded {sid} -> {path}")
    return 0


def cmd_reference(args) -> int:
    REFERENCE_DIR.mkdir(parents=True, exist_ok=True)
    golden: dict[str, Any] = {"format": "pollination-reference/1", "cases": []}
    failures = 0
    for sid, sc in BUILTIN_SCENARIOS.items():
        for policy in ("fcfs", "optimal"):
            result = run_scenario(sc, policy=policy)
            ref = reference_edges(sc, policy=policy)
            cmp = compare_result(sc, result)
            problems = audit_result(sc, result)
            case = {
                "scenario_id": sid,
                "policy": policy,
                "reference_edge_count": len(ref),
                "engine_edge_count": cmp["engine_count"],
                "match": cmp["match"],
                "audit_problems": problems,
                "reference_edges": ref,
            }
            golden["cases"].append(case)
            status = "OK " if cmp["match"] and not problems else "FAIL"
            if status == "FAIL":
                failures += 1
            print(f"[{status}] {sid:24s} {policy:8s} ref={len(ref):2d} engine={cmp['engine_count']:2d} "
                  f"audit={len(problems)}")
    out = Path(args.out) if args.out else GOLDEN_PATH
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(golden, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"独立参照 golden 已写入 {out}")
    return 1 if failures else 0


def cmd_practice(_args) -> int:
    return practice_main()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pollination", description="授粉配对项目命令行")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="列出内置场景与花期组合").set_defaults(func=cmd_list)

    p_run = sub.add_parser("run", help="运行场景并打印有效连线")
    p_run.add_argument("scenario_id")
    p_run.add_argument("--policy", choices=["fcfs", "optimal"], default=None)
    p_run.add_argument("--combo", default=None, help="花期组合 id")
    p_run.add_argument("--groups", default=None, help="逗号分隔的访花群 id（默认全部）")
    p_run.add_argument("--season", default=None, help="只看某一季")
    p_run.add_argument("--json", default=None, help="把完整结果写入 JSON 文件")
    p_run.add_argument("--trace", default=None, help="回查指定种子 id")
    p_run.set_defaults(func=cmd_run)

    p_seasons = sub.add_parser("seasons", help="逐季读出连线与当季栖地条件")
    p_seasons.add_argument("scenario_id")
    p_seasons.add_argument("--policy", choices=["fcfs", "optimal"], default="fcfs")
    p_seasons.add_argument("--combo", default=None)
    p_seasons.add_argument("--groups", default=None)
    p_seasons.add_argument("--season", default=None)
    p_seasons.add_argument("--json", default=None)
    p_seasons.add_argument("--trace", default=None)
    p_seasons.set_defaults(func=cmd_seasons)

    p_save = sub.add_parser("save-sample", help="把场景与输出存为独立样例 JSON")
    p_save.add_argument("scenario_id")
    p_save.add_argument("path_or_name", nargs="?", default=None)
    p_save.add_argument("--name", default=None)
    p_save.add_argument("--dir", default=None)
    p_save.add_argument("--policy", choices=["fcfs", "optimal"], default=None)
    p_save.add_argument("--combo", default=None)
    p_save.set_defaults(func=cmd_save_sample)

    sub.add_parser("seed-samples", help="生成 samples/ 下的内置独立样例").set_defaults(func=cmd_seed_samples)
    p_ref = sub.add_parser("reference", help="重算独立参照并写出 reference/expected_edges.json")
    p_ref.add_argument("--out", default=None)
    p_ref.set_defaults(func=cmd_reference)

    sub.add_parser("practice", help="运行练习场景独立断言").set_defaults(func=cmd_practice)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "save-sample" and args.path_or_name and not args.name:
        args.name = args.path_or_name
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
