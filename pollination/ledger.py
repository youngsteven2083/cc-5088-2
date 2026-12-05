"""访花事件账本：花株认领（claim-first）+ 果实系统两阶段 + 重送/撤回复盘。

这是对“重复访问同株导致一份花粉多次结实”的修补实现，分层如下：

1. **投递层（Operation 脚本）**：``deliver / redeliver / withdraw / close_bloom /
   harvest`` 五类操作构成可逐步复看的事件脚本。真实访花事件以
   ``visit_id`` 作为稳定事件身份 ``uid``；重送携带同一 ``uid`` 与新的投递尝试号。
2. **花株账本（PlantLedger / LedgerSession）**：每个访花事件先由账本认领。
   认领是原子的三重唯一约束：
   - 事件身份唯一：同一 ``uid`` 只产生一个认领，重送只返回既有认领（幂等）；
   - 花位唯一：认领绑定 ``(花期纪元 epoch_id, 受体植株, 花位序号)``，
     一个花位至多一个有效认领（授粉结果绑定花期与花序）；
   - 剂量槽唯一：认领成功的**同一刻**占用一个花粉剂量槽
     ``(load_id, dose_index)`` 并把负载剩余剂量减一（消耗时刻=认领时刻，
     早于收获；采集只创建负载，不消耗剂量）。
3. **果实系统**：``harvest`` 之后才把有效认领物化为种子；连线在认领成立时
   即记录为“有效授粉连线”。撤回（withdraw）是补偿命令：撤销认领、释放花位、
   归还剂量槽，并同步移除该谱系的连线/种子——谱系消退与花位释放成对发生，
   且只影响被撤回事件自身，其他植株的果实不回滚。
4. **同刻通知序**：同一 ``tick`` 批次内的花期关闭通知与访问回执按
   “批次开始时的花期状态”判定（花期窗口按整日包含 ``end_day``，与既有
   边界约定一致）；``receipt_first`` 与 ``close_first`` 两种顺序只改变回执
   日志次序，最终认领集合与供粉槽占用完全相同。

设计权衡（见 ``docs`` 风格说明，亦在复盘 API 的 ``design_tradeoff`` 中给出）：
- 仅按花粉实例撤销重复访问（以 load/dose 为幂等键）能拦住“同一剂量二次结实”，
  但拦不住同一事件在不同花位/不同花期纪元被重复落账；
- 仅把授粉结果绑定花期与花序（epoch+slot）能拦住花位重复占用，
  但拦不住事件重放导致的同一花粉剂量被多次引用；
- 因此本实现以**事件 UID 认领为主键**，以 ``epoch+slot`` 与 ``load+dose``
  两道容量约束为防御层，三者共同保证“同一供粉槽无法第二次结实”。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .model import Scenario, Season
from .results import ScenarioResult
from .engine import (
    POLICY_FCFS,
    _build_events,
    _resolve_groups,
    _effective_ttl,
    _evaluate,
    _pick_load,
    _collect_if_blooming,
    _make_records,
    run_season,
)
from .reference import reference_season_edges, audit_result
from .legacy import run_legacy_repro

LEDGER_FORMAT = "pollination-ledger/1"

OP_DELIVER = "deliver"
OP_REDELIVER = "redeliver"
OP_WITHDRAW = "withdraw"
OP_CLOSE = "close_bloom"
OP_HARVEST = "harvest"
ALL_OPS = (OP_DELIVER, OP_REDELIVER, OP_WITHDRAW, OP_CLOSE, OP_HARVEST)

ORDER_RECEIPT_FIRST = "receipt_first"
ORDER_CLOSE_FIRST = "close_first"
ORDERS = (ORDER_RECEIPT_FIRST, ORDER_CLOSE_FIRST)

SCRIPT_SIMPLE = "duplicate_feedback"
SCRIPT_MEADOW = "meadow_redeliver"
SCRIPT_TIMELINE = "ledger_timeline"

WITHDRAWN_RESULT = "withdrawn"
REASON_LABEL_EXTRA = {WITHDRAWN_RESULT: "已撤回补偿"}


@dataclass
class Operation:
    """脚本中的一个操作；``uid`` 是访花事件的稳定身份（重送不变）。"""

    op: str
    uid: str = ""
    day: Optional[int] = None
    plant_id: Optional[str] = None
    pollinator_id: Optional[str] = None
    group_id: Optional[str] = None
    tick: Optional[str] = None
    delivery_no: int = 1
    label: str = ""
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "op": self.op, "uid": self.uid, "day": self.day,
            "plant_id": self.plant_id, "pollinator_id": self.pollinator_id,
            "group_id": self.group_id, "tick": self.tick,
            "delivery_no": self.delivery_no, "label": self.label, "params": self.params,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Operation":
        return cls(
            op=d["op"], uid=d.get("uid", ""), day=d.get("day"),
            plant_id=d.get("plant_id"), pollinator_id=d.get("pollinator_id"),
            group_id=d.get("group_id"), tick=d.get("tick"),
            delivery_no=int(d.get("delivery_no", 1)),
            label=d.get("label", ""), params=dict(d.get("params", {})),
        )


@dataclass
class Claim:
    claim_id: str
    uid: str
    visit_id: str
    step: int
    day: int
    recipient_plant_id: str
    slot_index: int
    epoch_id: str
    load_id: str
    dose_index: int
    donor_plant_id: str
    pollinator_id: str
    group_id: str
    status: str = "active"  # active | withdrawn
    created_step: int = 0
    withdrawn_step: Optional[int] = None
    edge_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class Receipt:
    step: int
    op: str
    uid: str
    delivery_no: int
    outcome: str
    detail: str = ""
    claim_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class ClosureNotice:
    step: int
    plant_id: str
    day: int
    tick: Optional[str]
    order_seq: int

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


# ---------------------------------------------------------------------------
# 脚本构造
# ---------------------------------------------------------------------------

def _season(scenario: Scenario, season_id: Optional[str]) -> Season:
    if season_id:
        for s in scenario.seasons:
            if s.id == season_id:
                return s
        raise KeyError(f"未知季别: {season_id}（可选 {[s.id for s in scenario.seasons]}）")
    return scenario.seasons[0]


def timeline_operations(scenario: Scenario, season: Season,
                        group_ids: Optional[list[str]] = None) -> list[Operation]:
    """把场景路线展开为与引擎同序、同 visit_id 的投递操作流。"""
    groups = _resolve_groups(scenario, group_ids)
    events = _build_events(season, groups)
    ops: list[Operation] = []
    for e in events:
        ops.append(Operation(
            op=OP_DELIVER, uid=e.visit_id, day=e.day, plant_id=e.plant.id,
            pollinator_id=e.pollinator.id, group_id=e.group.id,
            label=f"投递 {e.visit_id}：第{e.day}天 {e.pollinator.name} → {e.plant.name or e.plant.id}",
        ))
    return ops


def _last_effective_visit_uid(scenario: Scenario, season: Season,
                             combo_id: Optional[str], group_ids: Optional[list[str]]) -> tuple[str, str, int]:
    """用既有 FCFS 引擎确定“末次有效授粉访花”的 uid/受体/日（重送目标）。"""
    result = run_season(scenario, season, policy=POLICY_FCFS,
                        combo_id=combo_id, group_ids=group_ids)
    if not result.edges:
        raise ValueError(
            f"季 {season.id} 在当前组合/访花群下没有有效连线，无法安排末次访花重送；"
            "请先在视图中确认配对可跑通（如简单样例）。"
        )
    last = sorted(result.edges, key=lambda e: (e.day, e.order))[-1]
    return last.visit_id, last.recipient_plant_id, last.day


def build_script(script_id: str, scenario: Scenario, season: Season,
                 combo_id: Optional[str] = None,
                 group_ids: Optional[list[str]] = None) -> list[Operation]:
    """构造内置复盘脚本的操作序列（规范序：同 tick 内回执先于关闭）。"""
    ops = timeline_operations(scenario, season, group_ids)

    if script_id == SCRIPT_TIMELINE:
        ops.append(Operation(op=OP_HARVEST, label="触发收获：按当前有效认领生成种子"))
        return ops

    if script_id in (SCRIPT_SIMPLE, SCRIPT_MEADOW):
        target_uid, target_plant, target_day = _last_effective_visit_uid(
            scenario, season, combo_id, group_ids)
        tick = f"tick-bloom-close-{target_uid}"
        for i, op in enumerate(ops):
            if op.uid == target_uid:
                op.tick = tick
                op.label += "（花期末日末次有效访花）"
                close = Operation(
                    op=OP_CLOSE, uid="", day=target_day, plant_id=target_plant,
                    tick=tick,
                    label=f"花期关闭通知：{target_plant} 第{target_day}天花期结束，"
                          f"与 {target_uid} 回执同刻到达",
                )
                ops.insert(i + 1, close)
                break
        target_op = next(o for o in ops if o.uid == target_uid)
        ops.append(Operation(
            op=OP_REDELIVER, uid=target_uid, day=target_day,
            plant_id=target_plant, pollinator_id=target_op.pollinator_id,
            group_id=target_op.group_id, delivery_no=2,
            label=f"通知总线重送末次访花 {target_uid}（同一事件身份第 2 次投递）",
        ))
        if script_id == SCRIPT_SIMPLE:
            ops.append(Operation(
                op=OP_WITHDRAW, uid=target_uid, day=target_day,
                plant_id=target_plant, pollinator_id=target_op.pollinator_id,
                group_id=target_op.group_id,
                label=f"撤回末次访花 {target_uid}：补偿撤销其认领、花位与花粉剂量",
            ))
        ops.append(Operation(op=OP_HARVEST, label="触发收获：果实系统按存活认领生成种子"))
        return ops

    raise KeyError(f"未知复盘脚本: {script_id!r}（可选 {[SCRIPT_SIMPLE, SCRIPT_MEADOW, SCRIPT_TIMELINE]}）")


def script_catalog() -> list[dict[str, Any]]:
    return [
        {
            "id": SCRIPT_SIMPLE,
            "title": "① 简单样例 · 重复访问反馈（重送 → 撤回 → 收获）",
            "scenario_id": "duplicate_visit_feedback",
            "season_id": "s_fb",
            "order_options": list(ORDERS),
            "description": (
                "三株花最小样例：D 采粉（2 剂量槽）→ R2 第1天结实 → R1 第2天花期末日"
                "末次结实；同刻花期关闭后重送末次访花，再撤回它并收获。观察重送去重、"
                "R1 谱系与花位一起消退、R2 果实保留。"
            ),
        },
        {
            "id": SCRIPT_MEADOW,
            "title": "② 两片错时草地 · 末日 L4 重送复盘",
            "scenario_id": "staggered_meadows",
            "season_id": "s_2024",
            "season_options": ["s_2024", "s_2025"],
            "order_options": list(ORDERS),
            "description": (
                "在现有两片错时开花草地的完整访花时间线上，把第8天 S1→L4（两季均为"
                "末次有效连线、L4 唯一花位且当日花期关闭）与关闭通知编入同刻批次，"
                "随后重送该事件。旧实现多出重复果实；账本在两种通知序下都只保留一条"
                "有效连线并与独立参照一致（2024 季 8 条 / 2025 季 3 条）。"
            ),
        },
        {
            "id": SCRIPT_TIMELINE,
            "title": "③ 当前关卡 · 逐访花时间线复看",
            "scenario_id": None,
            "season_id": None,
            "order_options": list(ORDERS),
            "description": "把当前已载入关卡的全部访花事件按序逐步回放，每步显示认领、花位与剂量槽变化。",
        },
    ]


def normalize_order(ops: list[Operation], order: str) -> list[Operation]:
    """按通知序重排同 tick 连续批次；不同 tick / 无 tick 的操作保持脚本顺序。"""
    if order not in ORDERS:
        raise ValueError(f"未知通知序: {order!r}（可选 {ORDERS}）")
    result = list(ops)
    i = 0
    close_priority = 0 if order == ORDER_CLOSE_FIRST else 1
    deliver_priority = 1 if order == ORDER_CLOSE_FIRST else 0
    while i < len(result):
        tick = result[i].tick
        if not tick:
            i += 1
            continue
        j = i
        while j < len(result) and result[j].tick == tick:
            j += 1
        block = result[i:j]
        if len(block) > 1:
            def priority(op: Operation) -> int:
                if op.op == OP_CLOSE:
                    return close_priority
                if op.op == OP_DELIVER:
                    return deliver_priority
                return 2
            block.sort(key=priority)
            result[i:j] = block
        i = j
    return result


# ---------------------------------------------------------------------------
# 账本会话
# ---------------------------------------------------------------------------

class LedgerSession:
    """对一个季执行脚本化操作，逐步产出快照。"""

    def __init__(self, scenario: Scenario, season: Season, *,
                 combo_id: Optional[str] = None,
                 group_ids: Optional[list[str]] = None,
                 order: str = ORDER_RECEIPT_FIRST):
        self.scenario = scenario
        self.season = season
        self.combo_id = combo_id
        self.group_ids = group_ids
        self.order = order
        self.ttl = _effective_ttl(scenario, season)
        groups = _resolve_groups(scenario, group_ids)
        self.events = _build_events(season, groups)
        self.event_by_uid = {e.visit_id: e for e in self.events}

        self.loads_by_poll: dict[str, list[Any]] = {}
        self.load_records: list[Any] = []
        self.seq_counter = [0]
        self.evaluations: dict[int, Any] = {}
        self.filled: dict[str, list[bool]] = {
            p.id: [False] * p.slots for p in season.all_plants()
        }
        self.slot_owner: dict[tuple[str, int], str] = {}
        self.slot_last_claim: dict[tuple[str, int], Claim] = {}
        self.active_matches: list[dict[str, Any]] = []
        self.claims: list[Claim] = []
        self.claim_by_uid: dict[str, Claim] = {}
        self.claim_by_id: dict[str, Claim] = {}
        self.receipts: list[Receipt] = []
        self.closures: list[ClosureNotice] = []
        self.snapshots: list[dict[str, Any]] = []
        self.harvested = False
        self._claim_seq = 0
        self._receipt_seq_by_uid: dict[str, int] = {}
        self._prev_edge_ids: set[tuple] = set()
        self._prev_seed_ids: set[tuple] = set()

    # -- 资源面板 ---------------------------------------------------------
    def epoch_id(self, plant_id: str, day: int) -> str:
        window = self.season.window_map().get(plant_id)
        if window is None:
            return f"epoch-{self.season.id}-{plant_id}-none"
        return f"epoch-{self.season.id}-{plant_id}-{window.start_day}-{window.end_day}"

    def slot_board(self) -> list[dict[str, Any]]:
        board = []
        for plant in self.season.all_plants():
            epoch = self.epoch_id(plant.id, 0)  # 窗口区间即纪元，与具体日无关
            for idx in range(plant.slots):
                key = (plant.id, idx)
                owner = self.slot_owner.get(key)
                claim = self.claim_by_id.get(owner) if owner else None
                if claim is not None:
                    status = claim.status
                    claim_uid = claim.uid
                    last_status = claim.status
                else:
                    last = self.slot_last_claim.get(key)
                    if last is not None and last.status == "withdrawn":
                        status = "withdrawn"
                        claim_uid = last.uid
                        last_status = "withdrawn"
                    else:
                        status = "free"
                        claim_uid = None
                        last_status = last.status if last is not None else None
                board.append({
                    "epoch_id": epoch,
                    "plant_id": plant.id,
                    "plant_name": plant.name or plant.id,
                    "slot_index": idx,
                    "occupied_by": owner,
                    "claim_uid": claim_uid,
                    "status": status,
                    "last_status": last_status,
                })
        return board

    def dose_board(self) -> list[dict[str, Any]]:
        rows = []
        for record in self.load_records:
            consumed: dict[int, Optional[Claim]] = {}
            for m in self.active_matches:
                if m["load"].load_id == record.load_id:
                    consumed[m["dose_index"]] = m["claim"]
            for dose_index in range(record.doses):
                claim = consumed.get(dose_index)
                rows.append({
                    "load_id": record.load_id,
                    "dose_index": dose_index,
                    "dose_no": dose_index + 1,
                    "source_plant_id": record.source_plant_id,
                    "collected_day": record.collected_day,
                    "ttl_days": record.ttl_days,
                    "consumed_by": claim.claim_id if claim else None,
                    "claim_uid": claim.uid if claim else None,
                    "status": "consumed" if claim else "free",
                })
        return rows

    def invariant_problems(self) -> list[str]:
        problems: list[str] = []
        seen_dose: dict[tuple[str, int], str] = {}
        seen_slot: dict[tuple[str, int], str] = {}
        for claim in self.claims:
            if claim.status != "active":
                continue
            dk = (claim.load_id, claim.dose_index)
            if dk in seen_dose:
                problems.append(f"剂量槽 {dk} 被 {seen_dose[dk]} 与 {claim.claim_id} 重复占用")
            seen_dose[dk] = claim.claim_id
            sk = (claim.recipient_plant_id, claim.slot_index)
            if sk in seen_slot:
                problems.append(f"花位 {sk} 被 {seen_slot[sk]} 与 {claim.claim_id} 重复占用")
            seen_slot[sk] = claim.claim_id
        for m in self.active_matches:
            load = m["load"]
            if load.remaining < 0:
                problems.append(f"负载 {load.load_id} 剩余剂量为负")
            used = sum(1 for x in self.active_matches if x["load"] is load)
            if used > load.doses:
                problems.append(f"负载 {load.load_id} 消耗 {used} 超过剂量 {load.doses}")
        return problems

    # -- 操作处理 ---------------------------------------------------------
    def _add_receipt(self, step: int, op: Operation, outcome: str,
                     detail: str = "", claim_id: Optional[str] = None) -> Receipt:
        delivery_no = self._receipt_seq_by_uid.get(op.uid, 0) + 1 if op.uid else 0
        if op.uid:
            self._receipt_seq_by_uid[op.uid] = delivery_no
        receipt = Receipt(step=step, op=op.op, uid=op.uid,
                          delivery_no=delivery_no, outcome=outcome,
                          detail=detail, claim_id=claim_id)
        self.receipts.append(receipt)
        return receipt

    def _deliver(self, op: Operation, step: int) -> None:
        if op.uid in self.claim_by_uid or any(r.uid == op.uid and r.op == OP_DELIVER
                                              for r in self.receipts):
            prior = self.claim_by_uid.get(op.uid)
            self._add_receipt(
                step, op, "duplicate",
                f"事件 {op.uid} 已进入账本（{('认领 ' + prior.claim_id) if prior else '已有投递记录'}），"
                "重复投递幂等忽略，不二次认领/消耗",
                prior.claim_id if prior else None)
            return

        event = self.event_by_uid.get(op.uid)
        if event is None:
            self._add_receipt(step, op, "unknown_event",
                              f"投递引用了季 {self.season.id} 路线中不存在的事件身份 {op.uid}")
            return

        ev = _evaluate(event, self.season, self.scenario, self.ttl, self.loads_by_poll)
        self.evaluations[event.sort_index] = ev

        if ev.rain or not ev.in_bloom:
            _collect_if_blooming(event, self.season, self.ttl,
                                 self.loads_by_poll, self.load_records, self.seq_counter)
            self._add_receipt(step, op, ev.reason, ev.detail)
            return

        chosen = _pick_load(ev.candidate_loads) if ev.candidate_loads else None
        free_slot = next((i for i, used in enumerate(self.filled[event.plant.id]) if not used), None)
        if chosen is not None and free_slot is not None:
            self._claim(event, chosen, free_slot, step, op)
        elif chosen is not None:
            ev.reason = "slot_full"
            ev.detail = f"{event.plant.name or event.plant.id} 的有效花位已全部占用"
            self._add_receipt(step, op, "slot_full", ev.detail)
        else:
            self._add_receipt(step, op, ev.reason or "no_pairing", ev.detail)

        _collect_if_blooming(event, self.season, self.ttl,
                             self.loads_by_poll, self.load_records, self.seq_counter)

    def _claim(self, event: Any, load: Any, slot_index: int, step: int, op: Operation) -> Claim:
        self._claim_seq += 1
        claim_id = f"CL-{self.season.id}-{self._claim_seq:03d}"
        dose_index = load.doses - load.remaining  # 消耗时刻=认领时刻；取当前下一个剂量槽
        load.remaining -= 1
        self.filled[event.plant.id][slot_index] = True
        claim = Claim(
            claim_id=claim_id, uid=event.visit_id, visit_id=event.visit_id, step=step,
            day=event.day, recipient_plant_id=event.plant.id, slot_index=slot_index,
            epoch_id=self.epoch_id(event.plant.id, event.day),
            load_id=load.load_id, dose_index=dose_index,
            donor_plant_id=load.source.id, pollinator_id=event.pollinator.id,
            group_id=event.group.id, status="active", created_step=step,
        )
        self.claims.append(claim)
        self.claim_by_uid[event.visit_id] = claim
        self.claim_by_id[claim_id] = claim
        self.slot_owner[(event.plant.id, slot_index)] = claim_id
        self.slot_last_claim[(event.plant.id, slot_index)] = claim
        self.active_matches.append({
            "event": event, "load": load, "slot_index": slot_index,
            "claim": claim, "dose_index": dose_index,
        })
        self._add_receipt(
            step, op, "claimed",
            f"花株账本认领 {claim_id}：{load.source.id} 花粉负载 {load.load_id} "
            f"剂量槽#{dose_index + 1} → {event.plant.id} 花位#{slot_index + 1}"
            f"（绑定 {claim.epoch_id}）；认领即刻消耗 1 剂量",
            claim_id,
        )
        return claim

    def _redeliver(self, op: Operation, step: int) -> None:
        claim = self.claim_by_uid.get(op.uid)
        if claim is not None:
            self._add_receipt(
                step, op, "duplicate",
                f"重送同一事件 {op.uid}：账本识别为重复投递（原认领 {claim.claim_id}，"
                f"状态 {claim.status}）；同一供粉剂量槽 {claim.load_id}#{claim.dose_index + 1} "
                f"与花位 {claim.recipient_plant_id}#{claim.slot_index + 1} 不会第二次结实",
                claim.claim_id,
            )
            return
        self._add_receipt(step, op, "redeliver_unclaimed",
                          f"重送事件 {op.uid} 此前未被认领（首次投递即失败/未知）；"
                          "重送不绕过配对约束，保持无认领")

    def _withdraw(self, op: Operation, step: int) -> None:
        claim = self.claim_by_uid.get(op.uid)
        if claim is None:
            self._add_receipt(step, op, "withdraw_no_claim",
                              f"撤回 {op.uid}：账本中没有对应认领，无需补偿")
            return
        if claim.status == "withdrawn":
            self._add_receipt(step, op, "withdraw_already",
                              f"认领 {claim.claim_id} 已撤回，重复撤回幂等忽略", claim.claim_id)
            return

        match = next((m for m in self.active_matches if m["claim"] is claim), None)
        if match is not None:
            self.active_matches.remove(match)
            load = match["load"]
            load.remaining += 1  # 归还剂量槽
        self.filled[claim.recipient_plant_id][claim.slot_index] = False
        self.slot_owner.pop((claim.recipient_plant_id, claim.slot_index), None)
        claim.status = "withdrawn"
        claim.withdrawn_step = step
        self._add_receipt(
            step, op, "withdrawn",
            f"撤回补偿 {claim.claim_id}（事件 {op.uid}）：连线/种子谱系撤销，"
            f"{claim.recipient_plant_id} 花位#{claim.slot_index + 1} 释放，"
            f"负载 {claim.load_id} 剂量槽#{claim.dose_index + 1} 归还；"
            "其他植株的认领与果实不受影响",
            claim.claim_id,
        )

    def _close(self, op: Operation, step: int, order_seq: int) -> None:
        notice = ClosureNotice(step=step, plant_id=op.plant_id or "", day=op.day or 0,
                               tick=op.tick, order_seq=order_seq)
        self.closures.append(notice)
        self._add_receipt(
            step, op, "bloom_closed",
            f"花期关闭通知已入账：{op.plant_id} 第{op.day}天关闭（同 tick={op.tick or '-'}，"
            f"批次内序号 {order_seq}）；按批次开始时花期状态判定，不改变同刻回执认领结果",
        )

    def _harvest(self, op: Operation, step: int) -> None:
        self.harvested = True
        self._add_receipt(step, op, "harvested",
                           f"果实系统收获：按 {len(self.active_matches)} 个有效认领生成/保留种子", )

    # -- 快照 -------------------------------------------------------------
    def _season_result_dict(self) -> dict[str, Any]:
        delivered_sort = {r.uid for r in self.receipts if r.op == OP_DELIVER}
        events_subset = [e for e in self.events if e.visit_id in delivered_sort]
        sr = _make_records(self.season, POLICY_FCFS, events_subset, self.evaluations,
                           self.active_matches, self.load_records, self.ttl)
        # 撤回事件的访花记录改为显式撤回态（其匹配已移出 active_matches）
        withdrawn_uids = {c.uid for c in self.claims if c.status == "withdrawn"}
        for visit in sr.visits:
            if visit.visit_id in withdrawn_uids:
                visit.result = WITHDRAWN_RESULT
                visit.edge_id = None
                visit.load_id = None
                visit.detail = "该访花认领已被撤回：有效连线、种子谱系与花位占用已成对补偿消退"
        if not self.harvested:
            sr.seeds = []
            sr.stats["seeds"] = 0
        return sr.to_dict()

    def _diff(self, season_dict: dict[str, Any]) -> dict[str, Any]:
        edge_ids = {
            (e["season_id"], e["day"], e["pollinator_id"], e["donor_plant_id"],
             e["recipient_plant_id"], e["slot_index"])
            for e in season_dict["edges"]
        }
        seed_ids = {
            (s["recipient_plant_id"], s["slot_index"], s["donor_plant_id"], s["visit_id"])
            for s in season_dict["seeds"]
        }
        added_edges = sorted(edge_ids - self._prev_edge_ids)
        removed_edges = sorted(self._prev_edge_ids - edge_ids)
        added_seeds = sorted(seed_ids - self._prev_seed_ids)
        removed_seeds = sorted(self._prev_seed_ids - seed_ids)
        self._prev_edge_ids = edge_ids
        self._prev_seed_ids = seed_ids
        return {
            "added_edges": [self._edge_brief(k) for k in added_edges],
            "removed_edges": [self._edge_brief(k) for k in removed_edges],
            "added_seeds": [list(k) for k in added_seeds],
            "removed_seeds": [list(k) for k in removed_seeds],
        }

    @staticmethod
    def _edge_brief(key: tuple) -> dict[str, Any]:
        season_id, day, pollinator, donor, recipient, slot = key
        return {"season_id": season_id, "day": day, "pollinator_id": pollinator,
                "donor_plant_id": donor, "recipient_plant_id": recipient,
                "slot_index": slot}

    def snapshot(self, step: int, op: Operation) -> dict[str, Any]:
        season_dict = self._season_result_dict()
        diff = self._diff(season_dict)
        snapshot = {
            "step": step,
            "op": op.to_dict(),
            "label": op.label or f"{op.op} {op.uid}".strip(),
            "order": self.order,
            "season": season_dict,
            "claims": [c.to_dict() for c in self.claims],
            "receipts": [r.to_dict() for r in self.receipts],
            "closures": [c.to_dict() for c in self.closures],
            "slot_board": self.slot_board(),
            "dose_board": self.dose_board(),
            "diff": diff,
            "invariants": {
                "active_claims": len(self.active_matches),
                "duplicate_receipts": sum(1 for r in self.receipts if r.outcome == "duplicate"),
                "withdrawn_claims": sum(1 for c in self.claims if c.status == "withdrawn"),
                "harvested": self.harvested,
                "problems": self.invariant_problems(),
            },
        }
        self.snapshots.append(snapshot)
        return snapshot

    def run(self, operations: list[Operation]) -> list[dict[str, Any]]:
        ordered = normalize_order(operations, self.order)
        order_seq = 0
        for step, op in enumerate(ordered):
            if op.op == OP_DELIVER:
                self._deliver(op, step)
            elif op.op == OP_REDELIVER:
                self._redeliver(op, step)
            elif op.op == OP_WITHDRAW:
                self._withdraw(op, step)
            elif op.op == OP_CLOSE:
                order_seq += 1
                self._close(op, step, order_seq)
            elif op.op == OP_HARVEST:
                self._harvest(op, step)
            else:
                self._add_receipt(step, op, "unknown_op", f"未知操作类型 {op.op}")
            self.snapshot(step, op)
        return self.snapshots

    # -- 结果投影 ---------------------------------------------------------
    def final_season_result(self) -> Any:
        """以最终快照的季节记录重建 SeasonResult（供审计/追溯）。"""
        from .results import SeasonResult
        d = self.snapshots[-1]["season"] if self.snapshots else self._season_result_dict()
        return SeasonResult(
            season_id=d["season_id"], season_name=d["season_name"],
            combo_id=self.combo_id, policy="ledger-claim",
            habitat=d["habitat"], effective_ttl_days=d["effective_ttl_days"],
            windows=d["windows"], visits=[_visit_from_dict(v) for v in d["visits"]],
            loads=[_load_from_dict(l) for l in d["loads"]],
            edges=[_edge_from_dict(e) for e in d["edges"]],
            seeds=[_seed_from_dict(s) for s in d["seeds"]],
            stats=d["stats"], notes=d["notes"],
        )


def _visit_from_dict(d: dict[str, Any]) -> Any:
    from .results import VisitRecord
    return VisitRecord(**{k: d.get(k) for k in VisitRecord.__dataclass_fields__})


def _load_from_dict(d: dict[str, Any]) -> Any:
    from .results import LoadRecord
    return LoadRecord(**{k: d.get(k) for k in LoadRecord.__dataclass_fields__})


def _edge_from_dict(d: dict[str, Any]) -> Any:
    from .results import EdgeRecord
    return EdgeRecord(**{k: d.get(k) for k in EdgeRecord.__dataclass_fields__})


def _seed_from_dict(d: dict[str, Any]) -> Any:
    from .results import SeedRecord
    return SeedRecord(**{k: d.get(k) for k in SeedRecord.__dataclass_fields__})


# ---------------------------------------------------------------------------
# 复盘报告
# ---------------------------------------------------------------------------

def _edge_key_set(season_dict: dict[str, Any]) -> list[list[Any]]:
    return sorted(
        [e["season_id"], e["day"], e["pollinator_id"], e["donor_plant_id"], e["recipient_plant_id"]]
        for e in season_dict["edges"]
    )


def run_session(scenario: Scenario, season: Season, operations: list[Operation],
                order: str = ORDER_RECEIPT_FIRST,
                combo_id: Optional[str] = None,
                group_ids: Optional[list[str]] = None) -> LedgerSession:
    """在花期组合临时生效的上下文中运行账本会话（不改原场景对象）。"""
    original_windows = season.bloom_windows
    combo = scenario.combo_by_id(combo_id) if combo_id else None
    if combo is not None and season.id in combo.windows_by_season:
        season.bloom_windows = combo.windows_by_season[season.id]
    try:
        session = LedgerSession(scenario, season, combo_id=combo_id,
                                group_ids=group_ids, order=order)
        session.run(operations)
        return session
    finally:
        season.bloom_windows = original_windows


def _summary_of(session: LedgerSession) -> dict[str, Any]:
    last = session.snapshots[-1]
    return {
        "order": session.order,
        "steps": len(session.snapshots),
        "edge_keys": _edge_key_set(last["season"]),
        "active_edges": len(last["season"]["edges"]),
        "seeds": len(last["season"]["seeds"]),
        "active_claims": last["invariants"]["active_claims"],
        "duplicate_receipts": last["invariants"]["duplicate_receipts"],
        "withdrawn_claims": last["invariants"]["withdrawn_claims"],
        "invariant_problems": last["invariants"]["problems"],
    }


def run_replay_report(body: dict[str, Any]) -> dict[str, Any]:
    """Web/CLI 共用的复盘入口：请求体见 web._api_ledger_replay。"""
    from .scenarios import BUILTIN_SCENARIOS

    scenario_dict = body.get("scenario")
    if scenario_dict:
        scenario = Scenario.from_dict(scenario_dict)
    else:
        script_id = body.get("script_id") or SCRIPT_TIMELINE
        sid = body.get("scenario_id")
        if not sid:
            catalog_entry = next((c for c in script_catalog() if c["id"] == script_id), None)
            sid = (catalog_entry or {}).get("scenario_id") or "duplicate_visit_feedback"
        scenario = BUILTIN_SCENARIOS[sid]

    script_id = body.get("script_id") or SCRIPT_TIMELINE
    season_id = body.get("season_id") or (
        "s_fb" if script_id == SCRIPT_SIMPLE else scenario.seasons[0].id)
    season = _season(scenario, season_id)
    combo_id = body.get("combo_id") or None
    group_ids = body.get("group_ids")
    order = body.get("order") or ORDER_RECEIPT_FIRST

    if body.get("operations"):
        operations = [Operation.from_dict(d) for d in body["operations"]]
    else:
        operations = build_script(script_id, scenario, season, combo_id, group_ids)

    # 主运行（请求的通知序）
    main = run_session(scenario, season, operations, order=order,
                       combo_id=combo_id, group_ids=group_ids)
    main_summary = _summary_of(main)
    main_season_result = main.final_season_result()
    main_scenario_result = ScenarioResult(
        scenario_id=scenario.id, scenario_name=scenario.name,
        policy="ledger-claim", combo_id=combo_id,
        released_group_ids=group_ids or [g.id for g in scenario.groups],
        seasons=[main_season_result],
    )
    main_audit = audit_result(scenario, main_scenario_result)

    # 另一通知序：只取摘要，确认同刻顺序不改变认领结果
    other_order = ORDER_CLOSE_FIRST if order == ORDER_RECEIPT_FIRST else ORDER_RECEIPT_FIRST
    alt = run_session(scenario, season, operations, order=other_order,
                      combo_id=combo_id, group_ids=group_ids)
    alt_summary = _summary_of(alt)
    order_identical = (main_summary["edge_keys"] == alt_summary["edge_keys"]
                       and main_summary["active_claims"] == alt_summary["active_claims"]
                       and not main_summary["invariant_problems"]
                       and not alt_summary["invariant_problems"])

    # 修补后的“干净重放”：去掉撤回操作（保留重送），应与既有引擎/参照逐连线一致
    clean_ops = [op for op in operations if op.op != OP_WITHDRAW]
    clean = run_session(scenario, season, clean_ops, order=order,
                        combo_id=combo_id, group_ids=group_ids)
    clean_summary = _summary_of(clean)
    engine_season = run_season(scenario, season, policy=POLICY_FCFS,
                               combo_id=combo_id, group_ids=group_ids)
    ref_edges = reference_season_edges(scenario, season, POLICY_FCFS, combo_id, group_ids)
    ref_keys = sorted(tuple(e["semantic_key"]) for e in ref_edges)
    clean_keys_tuples = [tuple(k) for k in clean_summary["edge_keys"]]
    clean_reference_match = clean_keys_tuples == ref_keys

    clean_season_result = clean.final_season_result()
    clean_scenario_result = ScenarioResult(
        scenario_id=scenario.id, scenario_name=scenario.name,
        policy="ledger-claim", combo_id=combo_id,
        released_group_ids=group_ids or [g.id for g in scenario.groups],
        seasons=[clean_season_result],
    )
    clean_audit = audit_result(scenario, clean_scenario_result)

    # 旧实现反馈复现（同样去掉撤回；旧管线无撤回补偿）
    legacy = run_legacy_repro(
        scenario, season,
        [op.to_dict() for op in normalize_order(clean_ops, order)],
        combo_id=combo_id, group_ids=group_ids,
    )

    return {
        "format": LEDGER_FORMAT,
        "scenario_id": scenario.id,
        "scenario_name": scenario.name,
        "season_id": season.id,
        "script_id": script_id if not body.get("operations") else "custom",
        "order": order,
        "orders": {
            order: main_summary,
            other_order: alt_summary,
        },
        "order_identical": order_identical,
        "script_operations": [op.to_dict() for op in normalize_order(operations, order)],
        "steps": main.snapshots,
        "main_summary": main_summary,
        "main_audit_problems": main_audit,
        "clean_patched": {
            "summary": clean_summary,
            "reference_keys": [list(k) for k in ref_keys],
            "reference_match": clean_reference_match,
            "audit_problems": clean_audit,
        },
        "baseline_engine": {
            "edge_count": len(engine_season.edges),
            "edge_keys": _edge_key_set(engine_season.to_dict()),
            "reference_count": len(ref_edges),
        },
        "legacy": legacy,
        "design_tradeoff": [
            "主键：事件 UID 认领幂等——重送同一访花事件只返回既有认领，从源头消除重复结实。",
            "防御层一：授粉结果绑定花期纪元 + 花序花位 (epoch_id, plant_id, slot_index)，花位容量唯一。",
            "防御层二：认领即刻占用花粉剂量槽 (load_id, dose_index)，消耗时刻早于收获；同一供粉槽至多一次。",
            "撤回=补偿命令：撤销认领并成对释放花位/归还剂量/移除谱系，作用域仅限该事件，不回滚其他植株果实。",
            "同刻批次按批次开始时花期状态判定，关闭通知与回执的处理序不影响认领集合。",
        ],
    }
