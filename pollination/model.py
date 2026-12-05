"""授粉配对的领域数据模型与序列化。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from . import SCHEMA_VERSION


def pollen_is_fresh(age_days: int, ttl_days: int) -> bool:
    """花粉时效约定：采集日记为第 0 天。

    有效期 ``ttl_days`` 天意味着在 ``age_days < ttl_days`` 时仍有活力；
    当 ``age_days == ttl_days`` 时恰好到达有效期边界，判定为过期
    （即“最后一次访问恰好过期”的可断言边界）。
    """
    return age_days >= 0 and age_days < ttl_days


@dataclass
class Species:
    id: str
    name: str
    color: str = "#8bc34a"
    self_compatible: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "color": self.color,
            "self_compatible": self.self_compatible,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Species":
        return cls(
            id=d["id"],
            name=d["name"],
            color=d.get("color", "#8bc34a"),
            self_compatible=bool(d.get("self_compatible", False)),
        )


@dataclass
class Compatibility:
    """物种间相容性矩阵（对称查询；未知物种对按不相容处理）。"""

    links: list[dict[str, Any]] = field(default_factory=list)

    def pair_ok(self, species_a: str, species_b: str) -> bool:
        if species_a == species_b:
            return True
        for link in self.links:
            a, b = link["a"], link["b"]
            if (a == species_a and b == species_b) or (a == species_b and b == species_a):
                return bool(link.get("ok", True))
        return False

    def can_pair(self, donor: "Plant", recipient: "Plant",
                 species_by_id: dict[str, Species]) -> bool:
        if donor.id == recipient.id:
            return bool(species_by_id[donor.species_id].self_compatible)
        return self.pair_ok(donor.species_id, recipient.species_id)

    def to_dict(self) -> dict[str, Any]:
        return {"links": self.links}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Compatibility":
        return cls(links=list(d.get("links", [])))


@dataclass
class BloomWindow:
    plant_id: str
    start_day: int
    end_day: int

    def contains(self, day: int) -> bool:
        return self.start_day <= day <= self.end_day

    def to_dict(self) -> dict[str, Any]:
        return {"plant_id": self.plant_id, "start_day": self.start_day, "end_day": self.end_day}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "BloomWindow":
        return cls(d["plant_id"], int(d["start_day"]), int(d["end_day"]))


@dataclass
class Habitat:
    """某一季生效的栖地条件。

    ``pollen_ttl_days`` 为 None 时回退到场景级默认花粉时效；
    ``rain_days`` 中的日期访花活动取消（虫媒不飞行），是真实生效的条件。
    其余字段为当季栖地读数，供回看。
    """

    id: str
    name: str
    pollen_ttl_days: Optional[int] = None
    rain_days: list[int] = field(default_factory=list)
    temperature_c: float = 20.0
    wind_ms: float = 1.0
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "pollen_ttl_days": self.pollen_ttl_days,
            "rain_days": list(self.rain_days),
            "temperature_c": self.temperature_c,
            "wind_ms": self.wind_ms,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Habitat":
        return cls(
            id=d["id"],
            name=d["name"],
            pollen_ttl_days=d.get("pollen_ttl_days"),
            rain_days=list(d.get("rain_days", [])),
            temperature_c=float(d.get("temperature_c", 20.0)),
            wind_ms=float(d.get("wind_ms", 1.0)),
            note=d.get("note", ""),
        )


@dataclass
class Plant:
    id: str
    species_id: str
    plot_id: str
    name: str = ""
    slots: int = 1
    pollen_doses: int = 3
    x: float = 0.5
    y: float = 0.5

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "species_id": self.species_id,
            "plot_id": self.plot_id,
            "name": self.name or self.id,
            "slots": self.slots,
            "pollen_doses": self.pollen_doses,
            "x": self.x,
            "y": self.y,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Plant":
        return cls(
            id=d["id"],
            species_id=d["species_id"],
            plot_id=d["plot_id"],
            name=d.get("name", ""),
            slots=int(d.get("slots", 1)),
            pollen_doses=int(d.get("pollen_doses", 3)),
            x=float(d.get("x", 0.5)),
            y=float(d.get("y", 0.5)),
        )


@dataclass
class Plot:
    id: str
    name: str
    plants: list[Plant] = field(default_factory=list)
    x: float = 0.04
    y: float = 0.08
    w: float = 0.92
    h: float = 0.84

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "plants": [p.to_dict() for p in self.plants],
            "x": self.x,
            "y": self.y,
            "w": self.w,
            "h": self.h,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Plot":
        return cls(
            id=d["id"],
            name=d["name"],
            plants=[Plant.from_dict(p) for p in d.get("plants", [])],
            x=float(d.get("x", 0.04)),
            y=float(d.get("y", 0.08)),
            w=float(d.get("w", 0.92)),
            h=float(d.get("h", 0.84)),
        )


@dataclass
class BloomCombo:
    """一种花期组合：可按季覆盖默认花期窗口。"""

    id: str
    name: str
    windows_by_season: dict[str, list[BloomWindow]] = field(default_factory=dict)
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "windows_by_season": {
                sid: [w.to_dict() for w in windows]
                for sid, windows in self.windows_by_season.items()
            },
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "BloomCombo":
        return cls(
            id=d["id"],
            name=d["name"],
            description=d.get("description", ""),
            windows_by_season={
                sid: [BloomWindow.from_dict(w) for w in windows]
                for sid, windows in d.get("windows_by_season", {}).items()
            },
        )


@dataclass
class Season:
    id: str
    name: str
    habitat: Habitat
    plots: list[Plot]
    bloom_windows: list[BloomWindow] = field(default_factory=list)

    def all_plants(self) -> list[Plant]:
        return [p for plot in self.plots for p in plot.plants]

    def plant_by_id(self) -> dict[str, Plant]:
        return {p.id: p for p in self.all_plants()}

    def window_map(self, combo: Optional[BloomCombo] = None) -> dict[str, BloomWindow]:
        if combo is not None and self.id in combo.windows_by_season:
            windows = combo.windows_by_season[self.id]
        else:
            windows = self.bloom_windows
        return {w.plant_id: w for w in windows}

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "habitat": self.habitat.to_dict(),
            "plots": [p.to_dict() for p in self.plots],
            "bloom_windows": [w.to_dict() for w in self.bloom_windows],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Season":
        return cls(
            id=d["id"],
            name=d["name"],
            habitat=Habitat.from_dict(d["habitat"]),
            plots=[Plot.from_dict(p) for p in d.get("plots", [])],
            bloom_windows=[BloomWindow.from_dict(w) for w in d.get("bloom_windows", [])],
        )


@dataclass
class VisitPlan:
    day: int
    plant_id: str

    def to_dict(self) -> dict[str, Any]:
        return {"day": self.day, "plant_id": self.plant_id}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "VisitPlan":
        return cls(int(d["day"]), d["plant_id"])


@dataclass
class Pollinator:
    id: str
    name: str
    route: list[VisitPlan] = field(default_factory=list)
    color: str = "#f9a825"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "color": self.color,
            "route": [v.to_dict() for v in self.route],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Pollinator":
        return cls(
            id=d["id"],
            name=d["name"],
            color=d.get("color", "#f9a825"),
            route=[VisitPlan.from_dict(v) for v in d.get("route", [])],
        )


@dataclass
class PollinatorGroup:
    id: str
    name: str
    arrival_day: int = 0
    pollinators: list[Pollinator] = field(default_factory=list)
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "arrival_day": self.arrival_day,
            "description": self.description,
            "pollinators": [p.to_dict() for p in self.pollinators],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PollinatorGroup":
        return cls(
            id=d["id"],
            name=d["name"],
            arrival_day=int(d.get("arrival_day", 0)),
            description=d.get("description", ""),
            pollinators=[Pollinator.from_dict(p) for p in d.get("pollinators", [])],
        )


@dataclass
class PracticeSpec:
    """练习场景的单一输入改动说明。"""

    mutation_path: str
    base_value: Any
    mutated_value: Any
    label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "mutation_path": self.mutation_path,
            "base_value": self.base_value,
            "mutated_value": self.mutated_value,
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PracticeSpec":
        return cls(
            mutation_path=d["mutation_path"],
            base_value=d.get("base_value"),
            mutated_value=d.get("mutated_value"),
            label=d.get("label", ""),
        )


@dataclass
class Scenario:
    id: str
    name: str
    description: str
    species: list[Species]
    compatibility: Compatibility
    seasons: list[Season]
    groups: list[PollinatorGroup]
    pollen_ttl_days: int = 2
    default_policy: str = "fcfs"
    combos: list[BloomCombo] = field(default_factory=list)
    practice: Optional[PracticeSpec] = None

    def species_by_id(self) -> dict[str, Species]:
        return {s.id: s for s in self.species}

    def combo_by_id(self, combo_id: Optional[str]) -> Optional[BloomCombo]:
        if not combo_id:
            return None
        for combo in self.combos:
            if combo.id == combo_id:
                return combo
        raise KeyError(f"未知花期组合: {combo_id}")

    def group_by_id(self) -> dict[str, PollinatorGroup]:
        return {g.id: g for g in self.groups}

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "pollen_ttl_days": self.pollen_ttl_days,
            "default_policy": self.default_policy,
            "species": [s.to_dict() for s in self.species],
            "compatibility": self.compatibility.to_dict(),
            "seasons": [s.to_dict() for s in self.seasons],
            "groups": [g.to_dict() for g in self.groups],
            "combos": [c.to_dict() for c in self.combos],
            "practice": self.practice.to_dict() if self.practice else None,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Scenario":
        return cls(
            id=d["id"],
            name=d["name"],
            description=d.get("description", ""),
            pollen_ttl_days=int(d.get("pollen_ttl_days", 2)),
            default_policy=d.get("default_policy", "fcfs"),
            species=[Species.from_dict(s) for s in d.get("species", [])],
            compatibility=Compatibility.from_dict(d.get("compatibility", {})),
            seasons=[Season.from_dict(s) for s in d.get("seasons", [])],
            groups=[PollinatorGroup.from_dict(g) for g in d.get("groups", [])],
            combos=[BloomCombo.from_dict(c) for c in d.get("combos", [])],
            practice=PracticeSpec.from_dict(d["practice"]) if d.get("practice") else None,
        )
