"""练习场景的独立断言（不依赖 pytest，可由 run_practice.py 直接运行）。

核心练习：``practice_boundary`` —— “最后一次访问恰好过期”。
基线只规定一个输入（花粉时效 2 天），改动为 3 天这一处输入，
并排核对两次运行的有效授粉连线，并对全部内置场景做独立参照与审计。
"""
from __future__ import annotations

import copy
from typing import Any, Callable

from .scenarios import (
    BUILTIN_SCENARIOS,
    practice_boundary,
    clone_with_ttl,
)
from .engine import run_scenario
from .model import pollen_is_fresh
from .reference import compare_result, audit_result, reference_edges


def leaf_diffs(base: Any, mutated: Any, path: str = "") -> list[tuple[str, Any, Any]]:
    """返回两个 JSON 化对象之间所有叶子级差异路径。"""
    diffs: list[tuple[str, Any, Any]] = []
    if isinstance(base, dict) and isinstance(mutated, dict):
        for key in sorted(set(base) | set(mutated)):
            child_path = f"{path}.{key}" if path else str(key)
            if key not in base or key not in mutated:
                diffs.append((child_path, base.get(key), mutated.get(key)))
            else:
                diffs.extend(leaf_diffs(base[key], mutated[key], child_path))
    elif isinstance(base, list) and isinstance(mutated, list):
        if len(base) != len(mutated):
            diffs.append((path + ".__len__", len(base), len(mutated)))
        for i, (a, b) in enumerate(zip(base, mutated)):
            diffs.extend(leaf_diffs(a, b, f"{path}[{i}]"))
    elif base != mutated:
        diffs.append((path, base, mutated))
    return diffs


class AssertionReport:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def check(self, name: str, condition: bool, detail: str = "") -> bool:
        self.items.append({"name": name, "ok": bool(condition), "detail": detail})
        return bool(condition)

    @property
    def all_passed(self) -> bool:
        return all(item["ok"] for item in self.items)

    def to_list(self) -> list[dict[str, Any]]:
        return list(self.items)


def _keys(result) -> set[tuple]:
    return {e.key() for e in result.all_edges()}


def run_practice_report() -> dict[str, Any]:
    report = AssertionReport()

    # 1) 时效边界约定 -----------------------------------------------------
    report.check(
        "时效边界约定：age=ttl-1 仍新鲜",
        pollen_is_fresh(1, 2) is True and pollen_is_fresh(0, 2) is True,
        "采集当天(age=0)与次日(age=1 < ttl=2)花粉有效",
    )
    report.check(
        "时效边界约定：age 恰好等于 ttl 判定过期（最后一次访问恰好过期）",
        pollen_is_fresh(2, 2) is False and pollen_is_fresh(3, 2) is False,
        "第 2 天落访时粉龄 age=2 == ttl=2，恰好到达边界并按过期处理",
    )

    # 2) 练习场景基线：ttl=2，最后一次访问恰好过期 ------------------------
    base_scenario = practice_boundary()
    base_result = run_scenario(base_scenario, policy="fcfs")
    base_season = base_result.seasons[0]
    last_visit = base_season.visits[-1]
    report.check(
        "基线（ttl=2）有效授粉连线为 0 条",
        len(base_result.all_edges()) == 0,
        f"实际连线数={len(base_result.all_edges())}",
    )
    report.check(
        "基线最后一次访花 V-s_practice-002 落在第2天且结果为 pollen_expired",
        last_visit.day == 2 and last_visit.plant_id == "R"
        and last_visit.result == "pollen_expired",
        f"visit={last_visit.visit_id} day={last_visit.day} result={last_visit.result}",
    )
    base_load = base_season.loads[0]
    report.check(
        "基线花粉负载记录来源 D、采集日0、时效2，边界年龄=2",
        base_load.source_plant_id == "D" and base_load.collected_day == 0
        and base_load.ttl_days == 2 and (last_visit.day - base_load.collected_day) == 2,
        f"load={base_load.load_id} source={base_load.source_plant_id}",
    )
    base_cmp = compare_result(base_scenario, base_result)
    report.check("基线引擎连线与独立参照完全一致", base_cmp["match"],
                 f"engine={base_cmp['engine_count']} ref={base_cmp['reference_count']}")
    report.check("基线结果通过供体追溯审计", audit_result(base_scenario, base_result) == [],
                 "; ".join(audit_result(base_scenario, base_result)))

    # 3) 唯一输入改动：pollen_ttl_days 2 -> 3 ------------------------------
    mutated_scenario = clone_with_ttl(base_scenario, 3)
    diffs = leaf_diffs(base_scenario.to_dict(), mutated_scenario.to_dict())
    report.check(
        "并排对照只改动一处输入：pollen_ttl_days 2→3",
        len(diffs) == 1 and diffs[0][0] == "pollen_ttl_days"
        and diffs[0][1] == 2 and diffs[0][2] == 3,
        f"差异路径={diffs}",
    )
    mutated_result = run_scenario(mutated_scenario, policy="fcfs")
    mutated_keys = _keys(mutated_result)
    report.check(
        "改动后同一线路产生恰好 1 条有效连线 D→R（第2天）",
        mutated_keys == {("s_practice", 2, "bee_boundary", "D", "R")},
        f"实际语义键={sorted(mutated_keys)}",
    )
    edge = mutated_result.all_edges()[0]
    report.check(
        "改动后连线记录粉龄2/时效3，确属边界内有效",
        edge.pollen_age_days == 2 and edge.ttl_days == 3
        and edge.donor_plant_id == "D" and edge.recipient_plant_id == "R",
        f"edge={edge.edge_id} age={edge.pollen_age_days}/{edge.ttl_days}",
    )
    mutated_cmp = compare_result(mutated_scenario, mutated_result)
    report.check("改动后引擎连线与独立参照完全一致", mutated_cmp["match"],
                 f"only_engine={mutated_cmp['only_in_engine']} only_ref={mutated_cmp['only_in_reference']}")
    mutated_audit = audit_result(mutated_scenario, mutated_result)
    report.check("改动后结果通过供体追溯审计", mutated_audit == [], "; ".join(mutated_audit))

    # 4) 每次结实都可回查供体 ---------------------------------------------
    seed = mutated_result.all_seeds()[0]
    trace = mutated_result.trace_seed(seed.seed_id)
    chain_text = " | ".join(trace["chain"]) if trace else ""
    report.check(
        "种子可回查完整链条：种子→有效连线→访花→花粉负载→供体",
        trace is not None
        and trace["edge"] is not None and trace["visit"] is not None
        and trace["pollen_load"] is not None
        and trace["pollen_load"]["source_plant_id"] == "D"
        and trace["visit"]["visit_id"] == edge.visit_id
        and trace["edge"]["load_id"] == edge.load_id,
        chain_text,
    )

    # 5) 策略竞争场景：FCFS 1 条 vs 最优 2 条且配对不同 --------------------
    comp = BUILTIN_SCENARIOS["policy_competition"]
    fcfs_comp = run_scenario(comp, policy="fcfs")
    opt_comp = run_scenario(comp, policy="optimal")
    fcfs_keys = _keys(fcfs_comp)
    opt_keys = _keys(opt_comp)
    report.check(
        "竞争场景 FCFS 仅 1 条连线：P 先占 A（D→A, 第1天）",
        fcfs_keys == {("s_comp", 1, "bee_P", "D", "A")},
        f"fcfs keys={sorted(fcfs_keys)}",
    )
    report.check(
        "竞争场景配对最优得到 2 条连线：D→B(P,第2天) 与 E→A(Q,第2天)",
        opt_keys == {("s_comp", 2, "bee_P", "D", "B"),
                     ("s_comp", 2, "bee_Q", "E", "A")},
        f"optimal keys={sorted(opt_keys)}",
    )
    for policy_name, result in (("fcfs", fcfs_comp), ("optimal", opt_comp)):
        cmp_ok = compare_result(comp, result)["match"]
        audit_ok = audit_result(comp, result) == []
        report.check(f"竞争场景 {policy_name} 与独立参照一致且审计通过",
                     cmp_ok and audit_ok,
                     f"reference_match={cmp_ok}; audit={audit_result(comp, result)}")

    # 6) 小图重走：超过花粉有效期的路线 -----------------------------------
    small = BUILTIN_SCENARIOS["small_graph_expiry"]
    small_base = run_scenario(small, policy="fcfs")
    small_keys = _keys(small_base)
    last_small_visit = small_base.seasons[0].visits[-1]
    report.check(
        "小图基线仅 A1→A2（第1天，有效期内）1 条连线",
        small_keys == {("s_small", 1, "bee_replay", "A1", "A2")},
        f"keys={sorted(small_keys)}",
    )
    report.check(
        "小图路线第3天抵达兼容异株 B1 时因花粉超时效失败",
        last_small_visit.plant_id == "B1" and last_small_visit.result == "pollen_expired",
        f"result={last_small_visit.result} detail={last_small_visit.detail}",
    )
    small_ext = copy.deepcopy(small)
    small_ext.seasons[0].habitat.pollen_ttl_days = 3
    small_ext_result = run_scenario(small_ext, policy="fcfs")
    small_ext_keys = _keys(small_ext_result)
    report.check(
        "把小图时效放宽到 3 天后，第3天路线新增 A2→B1 兼容异株连线",
        ("s_small", 3, "bee_replay", "A2", "B1") in small_ext_keys
        and ("s_small", 1, "bee_replay", "A1", "A2") in small_ext_keys,
        f"keys={sorted(small_ext_keys)}",
    )
    report.check("小图基线与独立参照一致、审计通过",
                 compare_result(small, small_base)["match"]
                 and audit_result(small, small_base) == [])

    # 7) 旗舰两片错时草地：逐季、双策略、独立参照与全量审计 ---------------
    meadow = BUILTIN_SCENARIOS["staggered_meadows"]
    meadow_fcfs = run_scenario(meadow, policy="fcfs")
    meadow_opt = run_scenario(meadow, policy="optimal")
    season_edge_counts = {sr.season_id: len(sr.edges) for sr in meadow_fcfs.seasons}
    report.check(
        "两片错时草地逐季读出连线（2024 晴暖 8 条 / 2025 多雨 3 条）",
        season_edge_counts == {"s_2024": 8, "s_2025": 3},
        f"counts={season_edge_counts}",
    )
    s2025 = next(s for s in meadow_fcfs.seasons if s.season_id == "s_2025")
    rain_visits = [v for v in s2025.visits if v.rain_skipped]
    report.check(
        "2025 季当季栖地雨日（第2、6天）真实取消 3 次访花",
        len(rain_visits) == 3 and {v.day for v in rain_visits} == {2, 6},
        f"rain visits={[(v.visit_id, v.day) for v in rain_visits]}",
    )
    swarm_edges = [e for e in meadow_fcfs.all_edges() if e.group_id == "g_swarm_last"]
    report.check(
        "花期最后一天（第8天）抵达的新蜂群 S1 在两季都真实占用 L4 花位并结实",
        len(swarm_edges) == 2
        and {e.season_id for e in swarm_edges} == {"s_2024", "s_2025"}
        and all(e.pollinator_id == "S1" and e.recipient_plant_id == "L4" and e.day == 8
                for e in swarm_edges),
        f"swarm edges={[(e.season_id, e.edge_id, e.pollinator_id, e.donor_plant_id, e.recipient_plant_id) for e in swarm_edges]}",
    )
    for policy_name, result in (("fcfs", meadow_fcfs), ("optimal", meadow_opt)):
        cmp = compare_result(meadow, result)
        problems = audit_result(meadow, result)
        report.check(f"旗舰样例 {policy_name} 与独立参照逐连线一致", cmp["match"],
                     f"only_engine={cmp['only_in_engine']} only_ref={cmp['only_in_reference']}")
        report.check(f"旗舰样例 {policy_name} 全部结实均可回查供体（审计无问题）",
                     problems == [], "; ".join(problems[:5]))

    # 8) 独立参照函数本身可重算且数量稳定 ---------------------------------
    ref_edges = reference_edges(meadow, policy="fcfs")
    report.check(
        "独立参照可直接重算旗舰连线（11 条 = 8+3）",
        len(ref_edges) == 11,
        f"reference edges={len(ref_edges)}",
    )

    return {
        "title": "授粉配对练习断言：最后一次访问恰好过期 + 供体可追溯",
        "all_passed": report.all_passed,
        "assertions": report.to_list(),
        "base": {
            "scenario": base_scenario.to_dict(),
            "result": base_result.to_dict(),
        },
        "mutated": {
            "scenario": mutated_scenario.to_dict(),
            "result": mutated_result.to_dict(),
            "changed_paths": [{"path": p, "base": a, "mutated": b} for p, a, b in diffs],
        },
        "comparison": {
            "base_edge_keys": sorted((list(k) for k in _keys(base_result)),
                                     key=lambda k: "|".join(map(str, k))),
            "mutated_edge_keys": sorted((list(k) for k in _keys(mutated_result)),
                                        key=lambda k: "|".join(map(str, k))),
        },
    }


def main() -> int:
    report = run_practice_report()
    print("=" * 78)
    print(report["title"])
    print("=" * 78)
    for item in report["assertions"]:
        mark = "PASS" if item["ok"] else "FAIL"
        print(f"[{mark}] {item['name']}")
        if not item["ok"] or item["detail"]:
            print(f"       {item['detail']}")
    print("-" * 78)
    passed = sum(1 for i in report["assertions"] if i["ok"])
    total = len(report["assertions"])
    print(f"断言通过 {passed}/{total}")
    print("并排核对：基线连线 =", report["comparison"]["base_edge_keys"])
    print("          改动后连线 =", report["comparison"]["mutated_edge_keys"])
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
