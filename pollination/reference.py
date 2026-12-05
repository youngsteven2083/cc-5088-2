"""有效授粉连线的独立参照实现与结果审计。

这里不复用 engine 的匹配流程，而是用另一种直白写法重算期望连线：
- FCFS：按事件顺序的函数式台账折叠；
- optimal：对极小场景做带容量约束的穷举搜索，取最大基数、
  并以 (事件序号, 负载序号) 字典序作为确定性平局规则。

``audit_result`` 则独立复核“每条结实都能回查供体”等不变量。
"""
from __future__ import annotations

from typing import Any, Optional

from .model import Scenario, Season, pollen_is_fresh
from .results import ScenarioResult
from . import POLICY_FCFS, POLICY_OPTIMAL


# ---------------------------------------------------------------------------
# 独立参照
# ---------------------------------------------------------------------------

def _season_windows(scenario: Scenario, season: Season, combo_id: Optional[str]):
    combo = scenario.combo_by_id(combo_id)
    if combo is not None and season.id in combo.windows_by_season:
        return {w.plant_id: w for w in combo.windows_by_season[season.id]}
    return {w.plant_id: w for w in season.bloom_windows}


def _flatten_events(scenario: Scenario, season: Season, group_ids: Optional[list[str]]):
    groups = scenario.groups
    if group_ids is not None:
        wanted = set(group_ids)
        groups = [g for g in groups if g.id in wanted]
    plant_map = {p.id: p for p in season.all_plants()}
    rows = []
    order = 0
    for group in groups:
        for poll in group.pollinators:
            for plan in poll.route:
                rows.append({
                    "order": order,
                    "day": plan.day,
                    "plant_id": plan.plant_id,
                    "plant": plant_map[plan.plant_id],
                    "group": group,
                    "poll": poll,
                })
                order += 1
    rows.sort(key=lambda r: (r["day"], r["order"]))
    for idx, row in enumerate(rows):
        row["idx"] = idx
    return rows


def _ttl_of(scenario: Scenario, season: Season) -> int:
    return season.habitat.pollen_ttl_days if season.habitat.pollen_ttl_days is not None else scenario.pollen_ttl_days


def _feasible_loads(event: dict, loads: list[dict], scenario: Scenario) -> list[dict]:
    target = event["plant"]
    species_by_id = scenario.species_by_id()
    out = []
    for load in loads:
        age = event["day"] - load["collected_day"]
        if not pollen_is_fresh(age, load["ttl_days"]):
            continue
        if not scenario.compatibility.can_pair(load["source_plant"], target, species_by_id):
            continue
        if load["doses_remaining"] <= 0:
            continue
        out.append(load)
    out.sort(key=lambda ld: (-ld["collected_day"], ld["seq"]))
    return out


def _collect(event: dict, ttl: int, loads_by_poll: dict[str, list[dict]], seq: list[int]) -> None:
    # 雨日是否采集由调用方依据 rain 集合判断；此处只处理花期内采集。
    plant = event["plant"]
    window = event["_windows"].get(plant.id)
    if not window or not window.contains(event["day"]):
        return
    seq[0] += 1
    load = {
        "load_id": f"R-L-{event['idx']:03d}-{seq[0]:03d}",
        "seq": seq[0],
        "poll_id": event["poll"].id,
        "source_plant": plant,
        "source_plant_id": plant.id,
        "source_species_id": plant.species_id,
        "collected_day": event["day"],
        "ttl_days": ttl,
        "doses": plant.pollen_doses,
        "doses_remaining": plant.pollen_doses,
    }
    loads_by_poll.setdefault(event["poll"].id, []).append(load)


def reference_season_edges(scenario: Scenario, season: Season, policy: str,
                           combo_id: Optional[str] = None,
                           group_ids: Optional[list[str]] = None) -> list[dict[str, Any]]:
    windows = _season_windows(scenario, season, combo_id)
    ttl = _ttl_of(scenario, season)
    rain = set(season.habitat.rain_days)
    events = _flatten_events(scenario, season, group_ids)
    for event in events:
        event["_windows"] = windows

    loads_by_poll: dict[str, list[dict]] = {}
    seq = [0]

    # 先走出时间台账，确定每个事件发生时可携带的负载
    ledger: list[dict] = []
    for event in events:
        is_rain = event["day"] in rain
        window = windows.get(event["plant_id"])
        in_bloom = bool(window and window.contains(event["day"]))
        incoming = list(loads_by_poll.get(event["poll"].id, []))
        feasible = [] if (is_rain or not in_bloom) else _feasible_loads(event, incoming, scenario)
        ledger.append({"event": event, "rain": is_rain, "in_bloom": in_bloom,
                       "feasible": feasible})
        if not is_rain:
            _collect(event, ttl, loads_by_poll, seq)

    matches: list[dict] = []

    if policy == POLICY_FCFS:
        used_slots: dict[str, int] = {p.id: 0 for p in season.all_plants()}
        used_doses: dict[str, int] = {}
        for item in ledger:
            event = item["event"]
            if item["rain"] or not item["in_bloom"]:
                continue
            plant = event["plant"]
            if used_slots[plant.id] >= plant.slots:
                continue
            load = item["feasible"][0] if item["feasible"] else None
            if load is None:
                continue
            if used_doses.get(load["load_id"], 0) >= load["doses"]:
                continue
            slot_index = used_slots[plant.id]
            used_slots[plant.id] += 1
            used_doses[load["load_id"]] = used_doses.get(load["load_id"], 0) + 1
            matches.append({"event_idx": event["idx"], "load": load, "slot_index": slot_index})

    elif policy == POLICY_OPTIMAL:
        # 穷举：每个事件可跳过或选用一个可行负载；约束负载剂量与花位容量。
        options_by_event: dict[int, list[dict]] = {}
        for item in ledger:
            event = item["event"]
            options_by_event[event["idx"]] = item["feasible"]
        plant_slots = {p.id: p.slots for p in season.all_plants()}
        event_index_by_idx = {e["idx"]: e for e in events}
        ordered_idx = [e["idx"] for e in events]

        best: list[tuple[int, int]] = []  # (event_idx, load_seq)
        best_sig: Optional[tuple] = None

        def signature(chosen: list[tuple[int, int]]) -> tuple:
            return tuple(sorted(chosen))

        def dfs(pos: int, chosen: list[tuple[int, int]],
                dose_used: dict[str, int], slot_used: dict[str, int]) -> None:
            nonlocal best, best_sig
            if pos == len(ordered_idx):
                sig = signature(chosen)
                if len(chosen) > len(best) or (
                    len(chosen) == len(best) and (best_sig is None or sig < best_sig)
                ):
                    best = list(chosen)
                    best_sig = sig
                return
            idx = ordered_idx[pos]
            event = event_index_by_idx[idx]
            # 上界剪枝
            remaining_capacity = 0
            for j in range(pos, len(ordered_idx)):
                e2 = event_index_by_idx[ordered_idx[j]]
                pid = e2["plant_id"]
                remaining_capacity += max(0, plant_slots[pid] - slot_used.get(pid, 0))
            if len(chosen) + min(len(ordered_idx) - pos, remaining_capacity) < len(best):
                return
            # 选择一个可行负载
            for load in options_by_event[idx]:
                if dose_used.get(load["load_id"], 0) >= load["doses"]:
                    continue
                pid = event["plant_id"]
                if slot_used.get(pid, 0) >= plant_slots[pid]:
                    continue
                chosen.append((idx, load["seq"]))
                dose_used[load["load_id"]] = dose_used.get(load["load_id"], 0) + 1
                slot_used[pid] = slot_used.get(pid, 0) + 1
                dfs(pos + 1, chosen, dose_used, slot_used)
                slot_used[pid] -= 1
                dose_used[load["load_id"]] -= 1
                chosen.pop()
            # 跳过该事件
            dfs(pos + 1, chosen, dose_used, slot_used)

        dfs(0, [], {}, {})
        load_by_seq: dict[int, dict] = {}
        for loads in loads_by_poll.values():
            for load in loads:
                load_by_seq[load["seq"]] = load
        per_plant: dict[str, list[int]] = {}
        for idx, load_seq in best:
            event = event_index_by_idx[idx]
            per_plant.setdefault(event["plant_id"], []).append(idx)
        slot_of: dict[int, int] = {}
        for pid, idxs in per_plant.items():
            for slot, idx in enumerate(sorted(idxs)):
                slot_of[idx] = slot
        for idx, load_seq in best:
            matches.append({
                "event_idx": idx,
                "load": load_by_seq[load_seq],
                "slot_index": slot_of[idx],
            })
    else:
        raise ValueError(f"未知策略 {policy!r}")

    matches.sort(key=lambda m: m["event_idx"])
    result = []
    for n, m in enumerate(matches, start=1):
        event = next(e for e in events if e["idx"] == m["event_idx"])
        load = m["load"]
        result.append({
            "edge_seq": n,
            "season_id": season.id,
            "day": event["day"],
            "pollinator_id": event["poll"].id,
            "pollinator_name": event["poll"].name,
            "group_id": event["group"].id,
            "donor_plant_id": load["source_plant_id"],
            "donor_plant_name": load["source_plant"].name or load["source_plant_id"],
            "donor_species_id": load["source_species_id"],
            "recipient_plant_id": event["plant_id"],
            "recipient_plant_name": event["plant"].name or event["plant_id"],
            "recipient_species_id": event["plant"].species_id,
            "slot_index": m["slot_index"],
            "load_id": load["load_id"],
            "collected_day": load["collected_day"],
            "pollen_age_days": event["day"] - load["collected_day"],
            "ttl_days": load["ttl_days"],
            "semantic_key": (
                season.id, event["day"], event["poll"].id,
                load["source_plant_id"], event["plant_id"],
            ),
        })
    return result


def reference_edges(scenario: Scenario, policy: str = POLICY_FCFS,
                    combo_id: Optional[str] = None,
                    group_ids: Optional[list[str]] = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for season in scenario.seasons:
        out.extend(reference_season_edges(scenario, season, policy, combo_id, group_ids))
    return out


def engine_edge_keys(result: ScenarioResult) -> set[tuple]:
    return {e.key() for e in result.all_edges()}


def reference_edge_keys(scenario: Scenario, policy: str, combo_id: Optional[str] = None,
                        group_ids: Optional[list[str]] = None) -> set[tuple]:
    return {tuple(e["semantic_key"]) for e in reference_edges(scenario, policy, combo_id, group_ids)}


def compare_result(scenario: Scenario, result: ScenarioResult) -> dict[str, Any]:
    """把引擎结果与独立参照逐连线核对。"""
    engine_keys = engine_edge_keys(result)
    ref = reference_edges(scenario, result.policy, result.combo_id, result.released_group_ids)
    ref_keys = {tuple(e["semantic_key"]) for e in ref}
    return {
        "match": engine_keys == ref_keys,
        "engine_count": len(engine_keys),
        "reference_count": len(ref_keys),
        "only_in_engine": sorted(engine_keys - ref_keys),
        "only_in_reference": sorted(ref_keys - engine_keys),
        "reference_edges": ref,
    }


# ---------------------------------------------------------------------------
# 结果审计：每次结实都可回查供体
# ---------------------------------------------------------------------------

def audit_result(scenario: Scenario, result: ScenarioResult) -> list[str]:
    problems: list[str] = []
    species_by_id = scenario.species_by_id()
    compat = scenario.compatibility

    for season_result in result.seasons:
        season = next(s for s in scenario.seasons if s.id == season_result.season_id)
        windows = {w["plant_id"]: w for w in season_result.windows}
        plant_map = {p.id: p for p in season.all_plants()}
        visit_map = {v.visit_id: v for v in season_result.visits}
        load_map = {l.load_id: l for l in season_result.loads}

        slot_owners: dict[tuple[str, int], str] = {}
        load_consumed: dict[str, int] = {}

        for edge in season_result.edges:
            tag = f"[{season.id}/{edge.edge_id}]"
            seed = next((s for s in season_result.seeds if s.seed_id == edge.seed_id), None)
            if seed is None:
                problems.append(f"{tag} 连线 {edge.edge_id} 没有对应种子")
                continue
            if seed.edge_id != edge.edge_id:
                problems.append(f"{tag} 种子 {seed.seed_id} 回链连线不一致")
            visit = visit_map.get(edge.visit_id)
            if visit is None:
                problems.append(f"{tag} 缺少访花记录 {edge.visit_id}")
            elif visit.edge_id != edge.edge_id or visit.result != "effective":
                problems.append(f"{tag} 访花 {edge.visit_id} 未标记为有效")
            load = load_map.get(edge.load_id)
            if load is None:
                problems.append(f"{tag} 缺少花粉负载 {edge.load_id}")
            else:
                if load.source_plant_id != edge.donor_plant_id:
                    problems.append(f"{tag} 负载来源 {load.source_plant_id} 与连线供体 {edge.donor_plant_id} 不一致")
                if load.source_species_id != edge.donor_species_id:
                    problems.append(f"{tag} 负载供体物种与连线记录不一致")
                if load.collected_day > edge.day:
                    problems.append(f"{tag} 采集日晚于授粉日")
                age = edge.day - load.collected_day
                if age != edge.pollen_age_days:
                    problems.append(f"{tag} 花粉年龄记录错误")
                if not pollen_is_fresh(age, load.ttl_days):
                    problems.append(f"{tag} 连线使用了已过期花粉（age={age}, ttl={load.ttl_days}）")
                load_consumed[load.load_id] = load_consumed.get(load.load_id, 0) + 1

            donor = plant_map.get(edge.donor_plant_id)
            recipient = plant_map.get(edge.recipient_plant_id)
            if donor is None or recipient is None:
                problems.append(f"{tag} 连线引用了不存在的植株")
                continue
            if not compat.can_pair(donor, recipient, species_by_id):
                problems.append(f"{tag} 供体 {donor.id} 与受体 {recipient.id} 实际不兼容")
            rw = windows.get(edge.recipient_plant_id)
            if not rw or not (rw["start_day"] <= edge.day <= rw["end_day"]):
                problems.append(f"{tag} 授粉日 {edge.day} 不在受体花期内")
            dw = windows.get(edge.donor_plant_id)
            if not dw or not (dw["start_day"] <= edge.collected_day <= dw["end_day"]):
                problems.append(f"{tag} 供体采集日 {edge.collected_day} 不在供体花期内")
            slot_key = (edge.recipient_plant_id, edge.slot_index)
            if slot_key in slot_owners:
                problems.append(f"{tag} 花位 {slot_key} 被重复占用（{slot_owners[slot_key]}）")
            slot_owners[slot_key] = edge.edge_id
            if edge.slot_index >= recipient.slots:
                problems.append(f"{tag} 槽位编号 {edge.slot_index} 超出 {recipient.id} 容量 {recipient.slots}")

        for load_id, used in load_consumed.items():
            load = load_map[load_id]
            if used > load.doses:
                problems.append(f"[{season.id}] 负载 {load_id} 消耗 {used} 超过剂量 {load.doses}")
            if load.doses_remaining != load.doses - used:
                problems.append(f"[{season.id}] 负载 {load_id} 剩余剂量 {load.doses_remaining} "
                                f"与守恒值 {load.doses - used} 不一致")

        for seed in season_result.seeds:
            if not seed.donor_plant_id or not seed.visit_id:
                problems.append(f"[{season.id}] 种子 {seed.seed_id} 缺少供体/访花回查字段")

    return problems
