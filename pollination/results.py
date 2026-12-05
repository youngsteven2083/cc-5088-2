"""仿真结果记录：访花、花粉负载、有效连线、种子与可追溯链。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from . import RESULT_VERSION


@dataclass
class LoadRecord:
    load_id: str
    pollinator_id: str
    pollinator_name: str
    source_plant_id: str
    source_plant_name: str
    source_species_id: str
    collected_day: int
    ttl_days: int
    doses: int
    doses_remaining: int
    expired_day: int

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class VisitRecord:
    visit_id: str
    pollinator_id: str
    pollinator_name: str
    group_id: str
    day: int
    order: int
    plant_id: str
    plant_name: str
    species_id: str
    in_bloom: bool
    rain_skipped: bool
    result: str
    detail: str = ""
    candidate_load_ids: list[str] = field(default_factory=list)
    load_id: Optional[str] = None
    edge_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class EdgeRecord:
    """一条“有效授粉连线”：一次真正占用有效花位并结实的访花配对。"""

    edge_id: str
    season_id: str
    day: int
    order: int
    visit_id: str
    pollinator_id: str
    pollinator_name: str
    group_id: str
    donor_plant_id: str
    donor_plant_name: str
    donor_species_id: str
    recipient_plant_id: str
    recipient_plant_name: str
    recipient_species_id: str
    slot_index: int
    load_id: str
    collected_day: int
    pollen_age_days: int
    ttl_days: int
    policy: str
    seed_id: str

    def key(self) -> tuple[str, int, str, str, str]:
        """独立参照使用的语义键（不含槽位编号）。"""
        return (
            self.season_id,
            self.day,
            self.pollinator_id,
            self.donor_plant_id,
            self.recipient_plant_id,
        )

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class SeedRecord:
    seed_id: str
    edge_id: str
    season_id: str
    recipient_plant_id: str
    recipient_plant_name: str
    slot_index: int
    donor_plant_id: str
    donor_plant_name: str
    pollinator_id: str
    pollinator_name: str
    visit_id: str
    day: int

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class SeasonResult:
    season_id: str
    season_name: str
    combo_id: Optional[str]
    policy: str
    habitat: dict[str, Any]
    effective_ttl_days: int
    windows: list[dict[str, Any]]
    visits: list[VisitRecord] = field(default_factory=list)
    loads: list[LoadRecord] = field(default_factory=list)
    edges: list[EdgeRecord] = field(default_factory=list)
    seeds: list[SeedRecord] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "season_id": self.season_id,
            "season_name": self.season_name,
            "combo_id": self.combo_id,
            "policy": self.policy,
            "habitat": self.habitat,
            "effective_ttl_days": self.effective_ttl_days,
            "windows": self.windows,
            "visits": [v.to_dict() for v in self.visits],
            "loads": [l.to_dict() for l in self.loads],
            "edges": [e.to_dict() for e in self.edges],
            "seeds": [s.to_dict() for s in self.seeds],
            "stats": self.stats,
            "notes": self.notes,
        }


@dataclass
class ScenarioResult:
    scenario_id: str
    scenario_name: str
    policy: str
    combo_id: Optional[str]
    released_group_ids: list[str]
    seasons: list[SeasonResult] = field(default_factory=list)
    result_version: str = RESULT_VERSION

    def all_edges(self) -> list[EdgeRecord]:
        return [e for season in self.seasons for e in season.edges]

    def all_seeds(self) -> list[SeedRecord]:
        return [s for season in self.seasons for s in season.seeds]

    def trace_seed(self, seed_id: str) -> Optional[dict[str, Any]]:
        for season in self.seasons:
            for seed in season.seeds:
                if seed.seed_id != seed_id:
                    continue
                edge = next((e for e in season.edges if e.edge_id == seed.edge_id), None)
                visit = next((v for v in season.visits if v.visit_id == seed.visit_id), None)
                load = next((l for l in season.loads if l.load_id == (edge.load_id if edge else None)), None)
                return {
                    "seed": seed.to_dict(),
                    "edge": edge.to_dict() if edge else None,
                    "visit": visit.to_dict() if visit else None,
                    "pollen_load": load.to_dict() if load else None,
                    "chain": [
                        f"种子 {seed.seed_id}（{seed.recipient_plant_name} 花位#{seed.slot_index + 1}）",
                        f"← 有效连线 {seed.edge_id}：供体 {seed.donor_plant_name} → 受体 {seed.recipient_plant_name}",
                        f"← 访花 {seed.visit_id}：{seed.pollinator_name} 于第 {seed.day} 天落访",
                        f"← 花粉负载 {load.load_id if load else '?'}：来自 {load.source_plant_name if load else seed.donor_plant_name}，"
                        f"第 {load.collected_day if load else '?'} 天采集，时效 {load.ttl_days if load else '?'} 天",
                    ],
                }
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "result_version": self.result_version,
            "scenario_id": self.scenario_id,
            "scenario_name": self.scenario_name,
            "policy": self.policy,
            "combo_id": self.combo_id,
            "released_group_ids": self.released_group_ids,
            "seasons": [s.to_dict() for s in self.seasons],
        }
