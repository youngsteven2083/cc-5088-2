"""逐日授粉配对仿真引擎。

规则（对所有策略一致的硬约束）：
1. 配对发生在访花事件上；访花当日受体必须处于花期窗口内。
2. 蜂携花粉按“负载”记录来源植株、采集日、时效与剂量；
   新鲜判定为 ``day - collected_day < ttl_days``，等于时效当天即过期。
3. 供体/受体物种必须满足相容性矩阵；同一植株自交还需物种自交亲和。
4. 每次有效配对消耗 1 剂量，并占用受体的一个有效花位（槽位），
   一个槽位至多结实一粒种子，种子可回查到具体访花、负载与供体。
5. 每段访花先完成“携粉落访/授粉”，再从当日开花的植株采集新花粉，
   因此同一次落访不会使用刚采集的自源花粉。

策略：
- ``fcfs``：事件按 (日, 全局顺序) 处理，最早可行者立即占用花位。
- ``optimal``：把全部可行 (负载→访花→花池) 候选建成容量网络，
  用 Edmonds-Karp 求最大基数配对（负载剂量、花位容量为约束），
  再按事件顺序规范化分配槽位编号。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .model import (
    Scenario,
    Season,
    Plant,
    PollinatorGroup,
    Pollinator,
    pollen_is_fresh,
)
from .results import (
    ScenarioResult,
    SeasonResult,
    VisitRecord,
    LoadRecord,
    EdgeRecord,
    SeedRecord,
)
from . import POLICY_FCFS, POLICY_OPTIMAL


# 访花结果原因码
R_EFFECTIVE = "effective"
R_RAIN = "rain_skipped"
R_NOT_BLOOM = "not_in_bloom"
R_NO_POLLEN = "no_pollen"
R_EXPIRED = "pollen_expired"
R_INCOMPATIBLE = "incompatible"
R_NO_DOSE = "no_dose"
R_SLOT_FULL = "slot_full"
R_NOT_SELECTED = "not_selected_optimal"


@dataclass
class _LoadRuntime:
    load_id: str
    pollinator_id: str
    source: Plant
    collected_day: int
    ttl_days: int
    doses: int
    remaining: int
    seq: int


@dataclass
class _Event:
    sort_index: int
    order: int
    day: int
    plant: Plant
    group: PollinatorGroup
    pollinator: Pollinator
    visit_id: str


@dataclass
class _Evaluation:
    in_bloom: bool
    rain: bool
    candidate_loads: list[_LoadRuntime] = field(default_factory=list)
    reason: str = ""
    detail: str = ""


class _FlowEdge:
    __slots__ = ("to", "rev", "cap", "init_cap", "meta")

    def __init__(self, to: int, rev: int, cap: int, meta: Optional[dict] = None):
        self.to = to
        self.rev = rev
        self.cap = cap
        self.init_cap = cap
        self.meta = meta or {}


class _MaxFlow:
    """确定性 Edmonds-Karp 最大流；邻接顺序即确定性 tie-break。"""

    def __init__(self, n: int):
        self.n = n
        self.g: list[list[_FlowEdge]] = [[] for _ in range(n)]

    def add_edge(self, u: int, v: int, cap: int, meta: Optional[dict] = None) -> _FlowEdge:
        forward = _FlowEdge(v, len(self.g[v]), cap, meta)
        backward = _FlowEdge(u, len(self.g[u]), 0, {"reverse": True})
        self.g[u].append(forward)
        self.g[v].append(backward)
        return forward

    def max_flow(self, s: int, t: int) -> int:
        flow = 0
        while True:
            prev_v = [-1] * self.n
            prev_e = [-1] * self.n
            seen = [False] * self.n
            queue = [s]
            seen[s] = True
            head = 0
            while head < len(queue) and not seen[t]:
                u = queue[head]
                head += 1
                for ei, edge in enumerate(self.g[u]):
                    if edge.cap > 0 and not seen[edge.to]:
                        seen[edge.to] = True
                        prev_v[edge.to] = u
                        prev_e[edge.to] = ei
                        if edge.to == t:
                            break
                        queue.append(edge.to)
            if not seen[t]:
                return flow
            add = 10**9
            v = t
            while v != s:
                u = prev_v[v]
                edge = self.g[u][prev_e[v]]
                add = min(add, edge.cap)
                v = u
            v = t
            while v != s:
                u = prev_v[v]
                ei = prev_e[v]
                edge = self.g[u][ei]
                edge.cap -= add
                self.g[v][edge.rev].cap += add
                v = u
            flow += add


def _resolve_groups(scenario: Scenario, group_ids: Optional[list[str]]) -> list[PollinatorGroup]:
    groups = scenario.groups
    if group_ids is not None:
        wanted = set(group_ids)
        groups = [g for g in groups if g.id in wanted]
        missing = wanted - {g.id for g in groups}
        if missing:
            raise KeyError(f"未知访花群: {sorted(missing)}")
    return groups


def _effective_ttl(scenario: Scenario, season: Season) -> int:
    return season.habitat.pollen_ttl_days if season.habitat.pollen_ttl_days is not None else scenario.pollen_ttl_days


def _build_events(season: Season, groups: list[PollinatorGroup]) -> list[_Event]:
    plant_map = season.plant_by_id()
    raw: list[tuple[int, int, int, str, PollinatorGroup, Pollinator]] = []
    order = 0
    for group in groups:
        for pollinator in group.pollinators:
            for plan in pollinator.route:
                if plan.plant_id not in plant_map:
                    raise KeyError(
                        f"场景路线引用了不存在的植株 {plan.plant_id}（{pollinator.id} 第{plan.day}天）"
                    )
                raw.append((plan.day, order, order, plan.plant_id, group, pollinator))
                order += 1
    raw.sort(key=lambda item: (item[0], item[1]))
    events: list[_Event] = []
    for sort_index, (day, ordinal, _order, plant_id, group, pollinator) in enumerate(raw):
        events.append(
            _Event(
                sort_index=sort_index,
                order=ordinal,
                day=day,
                plant=plant_map[plant_id],
                group=group,
                pollinator=pollinator,
                visit_id=f"V-{season.id}-{sort_index + 1:03d}",
            )
        )
    return events


def _evaluate(event: _Event, season: Season, scenario: Scenario, ttl: int,
              loads_by_poll: dict[str, list[_LoadRuntime]]) -> _Evaluation:
    habitat = season.habitat
    rain = event.day in set(habitat.rain_days)
    window = season.window_map().get(event.plant.id)
    in_bloom = bool(window and window.contains(event.day))
    if rain:
        return _Evaluation(in_bloom=in_bloom, rain=True, reason=R_RAIN,
                           detail=f"第 {event.day} 天在栖地雨日列表中，访花取消")
    if not in_bloom:
        return _Evaluation(in_bloom=False, rain=False, reason=R_NOT_BLOOM,
                           detail=f"受体 {event.plant.name or event.plant.id} 花期窗口外")

    species_by_id = scenario.species_by_id()
    candidates: list[_LoadRuntime] = []
    has_fresh = False
    has_compatible_fresh = False
    for load in loads_by_poll.get(event.pollinator.id, []):
        age = event.day - load.collected_day
        fresh = pollen_is_fresh(age, load.ttl_days)
        compatible = scenario.compatibility.can_pair(load.source, event.plant, species_by_id)
        if fresh:
            has_fresh = True
        if fresh and compatible and load.remaining > 0:
            candidates.append(load)
            has_compatible_fresh = True
    if not loads_by_poll.get(event.pollinator.id):
        return _Evaluation(True, False, reason=R_NO_POLLEN, detail="该访花者此前未采集过花粉")
    if not has_fresh:
        return _Evaluation(True, False, reason=R_EXPIRED,
                          detail="携带的全部花粉负载均已超过时效边界")
    if not has_compatible_fresh:
        fresh_compat = [
            ld for ld in loads_by_poll[event.pollinator.id]
            if pollen_is_fresh(event.day - ld.collected_day, ld.ttl_days)
            and scenario.compatibility.can_pair(ld.source, event.plant, species_by_id)
        ]
        if fresh_compat:
            return _Evaluation(True, False, reason=R_NO_DOSE, detail="可行花粉剂量已耗尽")
        return _Evaluation(True, False, reason=R_INCOMPATIBLE,
                          detail="新鲜花粉的供体物种与受体不兼容")
    return _Evaluation(True, False, candidate_loads=candidates)


def _pick_load(candidates: list[_LoadRuntime]) -> _LoadRuntime:
    return sorted(candidates, key=lambda ld: (-ld.collected_day, ld.seq))[0]


def _collect(event: _Event, ttl: int,
             loads_by_poll: dict[str, list[_LoadRuntime]],
             load_records: list[LoadRecord], seq_counter: list[int]) -> _LoadRuntime:
    seq_counter[0] += 1
    season_tag = event.visit_id.split("-")[1]
    load_id = f"L-{season_tag}-{seq_counter[0]:03d}"
    plant = event.plant
    runtime = _LoadRuntime(
        load_id=load_id,
        pollinator_id=event.pollinator.id,
        source=plant,
        collected_day=event.day,
        ttl_days=ttl,
        doses=plant.pollen_doses,
        remaining=plant.pollen_doses,
        seq=seq_counter[0],
    )
    loads_by_poll.setdefault(event.pollinator.id, []).append(runtime)
    load_records.append(
        LoadRecord(
            load_id=load_id,
            pollinator_id=event.pollinator.id,
            pollinator_name=event.pollinator.name,
            source_plant_id=plant.id,
            source_plant_name=plant.name or plant.id,
            source_species_id=plant.species_id,
            collected_day=event.day,
            ttl_days=ttl,
            doses=plant.pollen_doses,
            doses_remaining=plant.pollen_doses,
            expired_day=event.day + ttl,
        )
    )
    return runtime


def _make_records(season: Season, policy: str, events: list[_Event],
                  evaluations: dict[int, _Evaluation],
                  matches: list[dict], load_records: list[LoadRecord],
                  ttl: int) -> SeasonResult:
    """根据配对结果生成边、种子与访花记录，并回填负载剩余剂量。"""
    match_by_visit: dict[int, dict] = {m["event"].sort_index: m for m in matches}

    # 按事件顺序分配边号与种子号
    ordered_matches = sorted(matches, key=lambda m: m["event"].sort_index)
    edges: list[EdgeRecord] = []
    seeds: list[SeedRecord] = []
    edge_by_visit: dict[int, EdgeRecord] = {}

    # 槽位已在匹配阶段确定；这里只负责编号
    for idx, m in enumerate(ordered_matches, start=1):
        event: _Event = m["event"]
        load: _LoadRuntime = m["load"]
        slot_index: int = m["slot_index"]
        edge_id = f"E-{season.id}-{idx:04d}"
        seed_id = f"SD-{season.id}-{idx:04d}"
        age = event.day - load.collected_day
        edge = EdgeRecord(
            edge_id=edge_id,
            season_id=season.id,
            day=event.day,
            order=event.order,
            visit_id=event.visit_id,
            pollinator_id=event.pollinator.id,
            pollinator_name=event.pollinator.name,
            group_id=event.group.id,
            donor_plant_id=load.source.id,
            donor_plant_name=load.source.name or load.source.id,
            donor_species_id=load.source.species_id,
            recipient_plant_id=event.plant.id,
            recipient_plant_name=event.plant.name or event.plant.id,
            recipient_species_id=event.plant.species_id,
            slot_index=slot_index,
            load_id=load.load_id,
            collected_day=load.collected_day,
            pollen_age_days=age,
            ttl_days=load.ttl_days,
            policy=policy,
            seed_id=seed_id,
        )
        seed = SeedRecord(
            seed_id=seed_id,
            edge_id=edge_id,
            season_id=season.id,
            recipient_plant_id=event.plant.id,
            recipient_plant_name=event.plant.name or event.plant.id,
            slot_index=slot_index,
            donor_plant_id=load.source.id,
            donor_plant_name=load.source.name or load.source.id,
            pollinator_id=event.pollinator.id,
            pollinator_name=event.pollinator.name,
            visit_id=event.visit_id,
            day=event.day,
        )
        edges.append(edge)
        seeds.append(seed)
        edge_by_visit[event.sort_index] = edge

    visits: list[VisitRecord] = []
    reason_counts: dict[str, int] = {}
    for event in events:
        ev = evaluations[event.sort_index]
        match = match_by_visit.get(event.sort_index)
        if match is not None:
            edge = edge_by_visit[event.sort_index]
            result = R_EFFECTIVE
            detail = (
                f"占用 {event.plant.name or event.plant.id} 第 {edge.slot_index + 1} 个有效花位，"
                f"使用负载 {match['load'].load_id}（供体 {match['load'].source.name or match['load'].source.id}）"
            )
            used_load = match["load"]
            load_id = used_load.load_id
            edge_id = edge.edge_id
        else:
            result = ev.reason or R_NOT_SELECTED
            detail = ev.detail
            load_id = None
            edge_id = None
            if policy == POLICY_OPTIMAL and ev.candidate_loads and not ev.rain and ev.in_bloom:
                result = R_NOT_SELECTED
                detail = "存在可行配对，但在最大基数最优匹配中未被选中"
        reason_counts[result] = reason_counts.get(result, 0) + 1
        visits.append(
            VisitRecord(
                visit_id=event.visit_id,
                pollinator_id=event.pollinator.id,
                pollinator_name=event.pollinator.name,
                group_id=event.group.id,
                day=event.day,
                order=event.order,
                plant_id=event.plant.id,
                plant_name=event.plant.name or event.plant.id,
                species_id=event.plant.species_id,
                in_bloom=ev.in_bloom,
                rain_skipped=ev.rain,
                result=result,
                detail=detail,
                candidate_load_ids=[ld.load_id for ld in ev.candidate_loads],
                load_id=load_id,
                edge_id=edge_id,
            )
        )

    # 回填负载剩余剂量
    consumed_by_load: dict[str, int] = {}
    for m in matches:
        consumed_by_load[m["load"].load_id] = consumed_by_load.get(m["load"].load_id, 0) + 1
    for record in load_records:
        used = consumed_by_load.get(record.load_id, 0)
        record.doses_remaining = record.doses - used

    windows = [
        {"plant_id": w.plant_id, "start_day": w.start_day, "end_day": w.end_day,
         "in_bloom_map": {str(d): w.contains(d) for d in range(w.start_day, w.end_day + 1)}}
        for w in season.window_map().values()
    ]
    total_doses = sum(l.doses for l in load_records)
    consumed_doses = sum(consumed_by_load.values())
    stats = {
        "visit_total": len(events),
        "effective_edges": len(edges),
        "seeds": len(seeds),
        "loads_collected": len(load_records),
        "pollen_doses_total": total_doses,
        "pollen_doses_consumed": consumed_doses,
        "pollen_doses_remaining": total_doses - consumed_doses,
        "reason_counts": reason_counts,
    }
    notes: list[str] = []
    if season.habitat.pollen_ttl_days is not None:
        notes.append(f"当季栖地覆盖花粉时效为 {ttl} 天")
    else:
        notes.append(f"当季使用场景默认花粉时效 {ttl} 天")
    if season.habitat.rain_days:
        notes.append(f"雨日 {season.habitat.rain_days} 访花取消")
    last_bloom_day = max(w.end_day for w in season.window_map().values())
    if any(e.day == last_bloom_day for e in events):
        notes.append(f"花期最后一天为第 {last_bloom_day} 天（含当日抵达的新蜂群）")

    return SeasonResult(
        season_id=season.id,
        season_name=season.name,
        combo_id=None,  # 由 run_season 填充
        policy=policy,
        habitat=season.habitat.to_dict(),
        effective_ttl_days=ttl,
        windows=windows,
        visits=visits,
        loads=load_records,
        edges=edges,
        seeds=seeds,
        stats=stats,
        notes=notes,
    )


def _run_fcfs(season: Season, scenario: Scenario, events: list[_Event], ttl: int):
    loads_by_poll: dict[str, list[_LoadRuntime]] = {}
    load_records: list[LoadRecord] = []
    evaluations: dict[int, _Evaluation] = {}
    matches: list[dict] = []
    filled: dict[str, list[bool]] = {
        plant.id: [False] * plant.slots for plant in season.all_plants()
    }
    seq_counter = [0]

    for event in events:
        ev = _evaluate(event, season, scenario, ttl, loads_by_poll)
        evaluations[event.sort_index] = ev
        if ev.rain or not ev.in_bloom:
            _collect_if_blooming(event, season, ttl, loads_by_poll, load_records, seq_counter)
            continue
        chosen = _pick_load(ev.candidate_loads) if ev.candidate_loads else None
        if chosen is not None and any(not slot for slot in filled[event.plant.id]):
            slot_index = next(i for i, used in enumerate(filled[event.plant.id]) if not used)
            filled[event.plant.id][slot_index] = True
            chosen.remaining -= 1
            matches.append({"event": event, "load": chosen, "slot_index": slot_index})
        elif chosen is not None:
            ev.reason = R_SLOT_FULL
            ev.detail = f"{event.plant.name or event.plant.id} 的有效花位已全部占用"
        _collect_if_blooming(event, season, ttl, loads_by_poll, load_records, seq_counter)

    return _make_records(season, POLICY_FCFS, events, evaluations, matches, load_records, ttl)


def _collect_if_blooming(event: _Event, season: Season, ttl: int,
                         loads_by_poll, load_records, seq_counter) -> None:
    """访花后采集；雨日蜂不飞行故不采集，非花期无花粉可采。"""
    if event.day in set(season.habitat.rain_days):
        return
    window = season.window_map().get(event.plant.id)
    if window and window.contains(event.day):
        _collect(event, ttl, loads_by_poll, load_records, seq_counter)


def _run_optimal(season: Season, scenario: Scenario, events: list[_Event], ttl: int):
    loads_by_poll: dict[str, list[_LoadRuntime]] = {}
    load_records: list[LoadRecord] = []
    evaluations: dict[int, _Evaluation] = {}
    seq_counter = [0]

    # 第一遍：按时间推进，建立负载历史与每个访花的可行候选（剂量按初始容量入网络）
    for event in events:
        ev = _evaluate(event, season, scenario, ttl, loads_by_poll)
        evaluations[event.sort_index] = ev
        _collect_if_blooming(event, season, ttl, loads_by_poll, load_records, seq_counter)

    # 节点编号
    source = 0
    sink = 1
    load_nodes: dict[str, int] = {}
    attempt_nodes: dict[int, int] = {}
    plant_nodes: dict[str, int] = {}
    next_node = 2
    for load in load_records:
        load_nodes[load.load_id] = next_node
        next_node += 1
    for event in events:
        if evaluations[event.sort_index].rain or not evaluations[event.sort_index].in_bloom:
            continue
        attempt_nodes[event.sort_index] = next_node
        next_node += 1
    for plant in season.all_plants():
        plant_nodes[plant.id] = next_node
        next_node += 1

    flow = _MaxFlow(next_node)
    for record in load_records:
        flow.add_edge(source, load_nodes[record.load_id], record.doses,
                      {"kind": "source-load", "load_id": record.load_id})
    load_attempt_edges: list[tuple[_LoadRuntime, _Event, _FlowEdge]] = []
    for event in events:
        if event.sort_index not in attempt_nodes:
            continue
        an = attempt_nodes[event.sort_index]
        plant_node = plant_nodes[event.plant.id]
        flow.add_edge(an, plant_node, 1, {"kind": "attempt-plant", "visit_id": event.visit_id})
        for load in evaluations[event.sort_index].candidate_loads:
            edge = flow.add_edge(load_nodes[load.load_id], an, 1,
                                 {"kind": "load-attempt", "load_id": load.load_id,
                                  "visit_id": event.visit_id})
            load_attempt_edges.append((load, event, edge))
    for plant in season.all_plants():
        flow.add_edge(plant_nodes[plant.id], sink, plant.slots,
                       {"kind": "plant-sink", "plant_id": plant.id})

    flow.max_flow(source, sink)

    # 从原边流量恢复匹配
    matched_attempts: dict[int, tuple[_LoadRuntime, int]] = {}
    for load, event, edge in load_attempt_edges:
        if edge.init_cap - edge.cap == 1:
            matched_attempts[event.sort_index] = (load, event.plant.id)
    # 校验 attempt→plant 流量一致
    matches: list[dict] = []
    per_plant_events: dict[str, list[_Event]] = {}
    for sort_index, (load, plant_id) in matched_attempts.items():
        event = next(e for e in events if e.sort_index == sort_index)
        per_plant_events.setdefault(plant_id, []).append(event)
    slot_assignment: dict[int, int] = {}
    for plant_id, plant_events in per_plant_events.items():
        plant_events.sort(key=lambda e: e.sort_index)
        for slot_index, event in enumerate(plant_events):
            slot_assignment[event.sort_index] = slot_index
    for sort_index, (load, _plant_id) in matched_attempts.items():
        event = next(e for e in events if e.sort_index == sort_index)
        matches.append({"event": event, "load": load, "slot_index": slot_assignment[sort_index]})

    result = _make_records(season, POLICY_OPTIMAL, events, evaluations, matches, load_records, ttl)
    return result


def run_season(scenario: Scenario, season: Season, policy: str = POLICY_FCFS,
               combo_id: Optional[str] = None, group_ids: Optional[list[str]] = None) -> SeasonResult:
    combo = scenario.combo_by_id(combo_id)
    # 让 season.window_map 使用 combo：通过临时替换窗口实现（不改原对象）
    original_windows = season.bloom_windows
    if combo is not None and season.id in combo.windows_by_season:
        season.bloom_windows = combo.windows_by_season[season.id]
    try:
        groups = _resolve_groups(scenario, group_ids)
        ttl = _effective_ttl(scenario, season)
        events = _build_events(season, groups)
        if policy == POLICY_OPTIMAL:
            result = _run_optimal(season, scenario, events, ttl)
        elif policy == POLICY_FCFS:
            result = _run_fcfs(season, scenario, events, ttl)
        else:
            raise ValueError(f"未知配对策略: {policy!r}（支持 fcfs / optimal）")
    finally:
        season.bloom_windows = original_windows
    result.combo_id = combo_id
    return result


def run_scenario(scenario: Scenario, policy: Optional[str] = None,
                 combo_id: Optional[str] = None,
                 group_ids: Optional[list[str]] = None) -> ScenarioResult:
    policy = policy or scenario.default_policy
    released = [g.id for g in _resolve_groups(scenario, group_ids)]
    season_results = [
        run_season(scenario, season, policy=policy, combo_id=combo_id, group_ids=group_ids)
        for season in scenario.seasons
    ]
    return ScenarioResult(
        scenario_id=scenario.id,
        scenario_name=scenario.name,
        policy=policy,
        combo_id=combo_id,
        released_group_ids=released,
        seasons=season_results,
    )
