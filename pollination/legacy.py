"""旧实现（花株账本上线前的反馈路径）的可复现模型。

旧管线没有“事件身份 → 花株认领”这一层：

* 每次投递都被当作一次新的访花处理（静态路线里每个计划一个新 visit_id）；
* 通知总线对“已成功回执”的访花做至少一次重送时，果实反馈处理器没有
  幂等键，会把同一次授粉结果再次写给果实系统；
* 于是同一花粉实例（同一个 ``load_id`` 的同一个剂量槽）被第二次结实引用，
  受体花位被多算占用——即“重复访问同株导致一份花粉多次结实”的反馈。

本模块刻意保留这条出错分支，用来证明：
1. 两片错时草地（以及简单反馈样例）在旧实现下确实产生多余连线/种子与审计违例；
2. ``pollination.ledger`` 的认领账本在同一操作脚本上把重送去重、把撤回做成
   补偿，最终有效连线与独立参照一致。

它复用 ``engine.run_season`` 的正常 FCFS 结果作为“首次投递”的正确基线，
只在重送操作上叠加旧反馈缺陷，避免把既有配对规则的差异混入本次复现。
"""
from __future__ import annotations

import copy
from typing import Any, Optional

from .model import Scenario, Season
from .engine import run_season, POLICY_FCFS
from .results import EdgeRecord, SeedRecord


def _edge_identity(e: dict[str, Any]) -> tuple:
    return (e["season_id"], e["day"], e["pollinator_id"],
            e["donor_plant_id"], e["recipient_plant_id"])


def run_legacy_repro(scenario: Scenario, season: Season, operations: list[dict],
                     combo_id: Optional[str] = None,
                     group_ids: Optional[list[str]] = None) -> dict[str, Any]:
    """在给定操作脚本（dict 化的 Operation）上跑旧反馈管线。

    ``operations`` 通常是已按通知序归一化、且去掉 ``withdraw`` 的重放脚本
    （旧实现没有撤回补偿语义）。返回旧实现的最终季节输出、逐步日志与违例。
    """
    baseline = run_season(scenario, season, policy=POLICY_FCFS,
                          combo_id=combo_id, group_ids=group_ids)
    season_dict = baseline.to_dict()
    edges = season_dict["edges"]
    seeds = season_dict["seeds"]
    visits = season_dict["visits"]
    plants = {p.id: p for plot in season.plots for p in plot.plants}

    edge_by_visit = {e["visit_id"]: e for e in edges}
    # 每个负载在基线中被消耗的剂量槽序号（按事件顺序近似 FCFS 分配）
    dose_index_of_edge: dict[str, int] = {}
    load_use: dict[str, int] = {}
    for e in sorted(edges, key=lambda x: (x["day"], x["order"])):
        idx = load_use.get(e["load_id"], 0)
        load_use[e["load_id"]] = idx + 1
        dose_index_of_edge[e["edge_id"]] = idx

    # 旧管线已有的花位占用计数（含基线）
    slot_used: dict[tuple[str, int], int] = {}
    for e in edges:
        slot_used[(e["recipient_plant_id"], e["slot_index"])] = \
            slot_used.get((e["recipient_plant_id"], e["slot_index"]), 0) + 1

    violations: list[dict[str, str]] = []
    emissions: list[dict[str, Any]] = []
    step_logs: list[dict[str, Any]] = []
    dup_seq = 0

    for step_index, op in enumerate(operations):
        kind = op.get("op")
        log: dict[str, Any] = {"step": step_index, "op": op, "added_edge_ids": []}
        if kind == "redeliver":
            uid = op.get("uid", "")
            base = edge_by_visit.get(uid)
            if base is None:
                log["note"] = f"重送事件 {uid} 在旧管线中没有成功授粉基线，按普通重投递忽略"
                step_logs.append(log)
                continue
            dup_seq += 1
            dup_edge_id = f"E-LEG-{season.id}-{dup_seq:04d}"
            dup_seed_id = f"SD-LEG-{season.id}-{dup_seq:04d}"
            recipient = plants.get(base["recipient_plant_id"])
            recipient_slots = recipient.slots if recipient else base["slot_index"] + 1

            # 旧反馈处理器重新分配花位：先找该受体第一个“它以为空闲”的槽；
            # 若容量已满，仍把成功反馈写回原槽（花位重复占用）。
            occupied_for_plant = {
                idx for (pid, idx), count in slot_used.items()
                if pid == base["recipient_plant_id"] and count > 0
            }
            next_slot = 0
            while next_slot < recipient_slots and next_slot in occupied_for_plant:
                next_slot += 1
            if next_slot >= recipient_slots:
                assigned_slot = base["slot_index"]
                slot_problem = (
                    f"花位重复占用：受体 {base['recipient_plant_id']} 第 {assigned_slot + 1} 个花位"
                    f"同时被 {base['edge_id']} 与重送产生的 {dup_edge_id} 占用"
                )
                violations.append({"code": "slot_double_occupancy", "detail": slot_problem})
            else:
                assigned_slot = next_slot
                slot_used[(base["recipient_plant_id"], assigned_slot)] = \
                    slot_used.get((base["recipient_plant_id"], assigned_slot), 0) + 1

            base_dose = dose_index_of_edge.get(base["edge_id"], 0)
            dup_edge = dict(base)
            dup_edge.update({
                "edge_id": dup_edge_id,
                "seed_id": dup_seed_id,
                "slot_index": assigned_slot,
                "policy": "legacy-feedback",
                "legacy_duplicate": True,
                "redeliver_of": uid,
                "redeliver_step": step_index,
                "dose_index": base_dose,
                "feedback_attempt": dup_seq,
            })
            dup_seed = {
                "seed_id": dup_seed_id,
                "edge_id": dup_edge_id,
                "season_id": season.id,
                "recipient_plant_id": base["recipient_plant_id"],
                "recipient_plant_name": base["recipient_plant_name"],
                "slot_index": assigned_slot,
                "donor_plant_id": base["donor_plant_id"],
                "donor_plant_name": base["donor_plant_name"],
                "pollinator_id": base["pollinator_id"],
                "pollinator_name": base["pollinator_name"],
                "visit_id": uid,
                "day": base["day"],
                "legacy_duplicate": True,
                "redeliver_of": uid,
            }
            edges.append(dup_edge)
            seeds.append(dup_seed)
            emissions.append({"edge": dup_edge, "seed": dup_seed, "base_edge_id": base["edge_id"]})
            log["added_edge_ids"].append(dup_edge_id)

            violations.append({
                "code": "duplicate_fruit",
                "detail": (
                    f"旧实现把重送回执 {uid} 当作新结实：{dup_edge_id}（种子 {dup_seed_id}）"
                    f"与首次 {base['edge_id']} 语义完全相同 "
                    f"{base['donor_plant_id']}→{base['recipient_plant_id']}（第{base['day']}天）"
                ),
            })
            violations.append({
                "code": "pollen_slot_reused",
                "detail": (
                    f"同一花粉负载 {base['load_id']} 的第 {base_dose + 1} 个剂量槽"
                    f"被 {base['seed_id']} 与 {dup_seed_id} 两次引用：一份花粉多次结实，"
                    f"消耗时刻未被认领账本约束"
                ),
            })
            # 对应的旧访花回执也被反馈管线重复登记一次（visit 列表追加重复回执行）
            dup_visit = dict(visits[[i for i, v in enumerate(visits)
                                     if v["visit_id"] == uid][0]]) if any(
                v["visit_id"] == uid for v in visits) else None
            if dup_visit is not None:
                dup_visit.update({
                    "visit_id": f"{uid}#REDUP{dup_seq}",
                    "result": "effective",
                    "edge_id": dup_edge_id,
                    "load_id": base["load_id"],
                    "detail": f"旧反馈管线对重送 {uid} 重复发放授粉成功回执并再次结实",
                    "legacy_duplicate": True,
                    "redeliver_of": uid,
                })
                visits.append(dup_visit)
        elif kind == "withdraw":
            log["note"] = "旧实现没有花株账本与撤回补偿分支，撤回操作被忽略（谱系与花位不回滚）"
        elif kind == "close_bloom":
            log["note"] = f"旧管线记录花期关闭通知：{op.get('plant_id')} 第{op.get('day')}天"
        elif kind == "harvest":
            log["note"] = "旧管线在每次成功回执时已即时结实，收获动作不做幂等账实核对"
        step_logs.append(log)

    season_dict["stats"]["effective_edges"] = len(edges)
    season_dict["stats"]["seeds"] = len(seeds)
    season_dict["stats"]["legacy_duplicate_edges"] = len(emissions)
    season_dict["stats"]["visit_total"] = len(visits)
    season_dict["notes"] = list(season_dict.get("notes", [])) + [
        f"旧实现反馈复现：{len(emissions)} 条重送重复连线、{len(violations)} 项违例",
    ]
    return {
        "format": "pollination-legacy/1",
        "season_id": season.id,
        "season": season_dict,
        "steps": step_logs,
        "emissions": emissions,
        "violations": violations,
        "duplicate_count": len(emissions),
        "edge_count": len(edges),
        "seed_count": len(seeds),
        "fails_as_expected": bool(violations) and len(emissions) > 0,
    }
