"""内置场景库。

- ``practice_boundary``：练习场景，“最后一次访问恰好过期”，单一输入改动对照。
- ``small_graph_expiry``：两株同种花 + 一株兼容异株的小图，重走超过花粉有效期的路线。
- ``policy_competition``：同一末位花位的竞争，FCFS 与配对最优结果不同。
- ``staggered_meadows``：两片错时开花的草地缩为两个地块、少量植株，
  含两个季节、三种花期组合、当季栖地条件与花期最后一天抵达的新蜂群，
  可存为独立样例并重开回查输出。
"""
from __future__ import annotations

import copy
from typing import Optional

from .model import (
    Scenario,
    Species,
    Compatibility,
    Season,
    Habitat,
    Plot,
    Plant,
    BloomWindow,
    BloomCombo,
    PollinatorGroup,
    Pollinator,
    VisitPlan,
    PracticeSpec,
)


def w(plant_id: str, start: int, end: int) -> BloomWindow:
    return BloomWindow(plant_id=plant_id, start_day=start, end_day=end)


# 物种与相容性 -------------------------------------------------------------

def meadow_species() -> list[Species]:
    return [
        Species(id="clover", name="白车轴草（同种可异株配对）", color="#7cb342"),
        Species(id="trefoil", name="百脉根（与白三叶兼容异株）", color="#ffb300"),
        Species(id="buttercup", name="毛茛（与上述物种不兼容）", color="#ef5350"),
    ]


def meadow_compatibility() -> Compatibility:
    return Compatibility(links=[
        {"a": "clover", "b": "clover", "ok": True, "note": "同种不同植株可配对"},
        {"a": "clover", "b": "trefoil", "ok": True, "note": "兼容异株"},
        {"a": "trefoil", "b": "trefoil", "ok": True, "note": "同种不同植株可配对"},
        {"a": "clover", "b": "buttercup", "ok": False, "note": "物种不兼容"},
        {"a": "trefoil", "b": "buttercup", "ok": False, "note": "物种不兼容"},
    ])


def meadow_plots() -> list[Plot]:
    """两片草地缩成的两个地块，每块少量植株；坐标为画布归一化位置。"""
    early = Plot(
        id="plot_early", name="早花草地 · 西坡",
        x=0.03, y=0.08, w=0.45, h=0.86,
        plants=[
            Plant(id="E1", species_id="clover", plot_id="plot_early",
                  name="早草·白三叶 E1", slots=2, pollen_doses=3, x=0.15, y=0.28),
            Plant(id="E2", species_id="clover", plot_id="plot_early",
                  name="早草·白三叶 E2", slots=1, pollen_doses=3, x=0.31, y=0.52),
            Plant(id="E3", species_id="buttercup", plot_id="plot_early",
                  name="早草·毛茛 E3", slots=1, pollen_doses=2, x=0.16, y=0.77),
        ],
    )
    late = Plot(
        id="plot_late", name="晚花草地 · 东坡",
        x=0.52, y=0.08, w=0.45, h=0.86,
        plants=[
            Plant(id="L1", species_id="trefoil", plot_id="plot_late",
                  name="晚草·百脉根 L1", slots=2, pollen_doses=3, x=0.64, y=0.26),
            Plant(id="L2", species_id="trefoil", plot_id="plot_late",
                  name="晚草·百脉根 L2", slots=2, pollen_doses=2, x=0.80, y=0.50),
            Plant(id="L3", species_id="clover", plot_id="plot_late",
                  name="晚草·白三叶 L3", slots=1, pollen_doses=3, x=0.64, y=0.74),
            Plant(id="L4", species_id="trefoil", plot_id="plot_late",
                  name="晚草·百脉根 L4（新蜂群落点）", slots=1, pollen_doses=2, x=0.85, y=0.82),
        ],
    )
    return [early, late]


# 练习场景 -----------------------------------------------------------------

def practice_boundary() -> Scenario:
    season = Season(
        id="s_practice",
        name="练习季 · 边界时刻",
        habitat=Habitat(
            id="h_practice", name="标准练习栖地",
            pollen_ttl_days=None, rain_days=[],
            temperature_c=22.0, wind_ms=1.0,
            note="标准晴暖条件；花粉时效取场景默认值 2 天，无雨日。",
        ),
        plots=[Plot(
            id="plot_practice", name="练习地块（一株供体 + 一株兼容异株）",
            x=0.05, y=0.18, w=0.90, h=0.64,
            plants=[
                Plant(id="D", species_id="clover", plot_id="plot_practice",
                      name="供体株 D（白三叶）", slots=1, pollen_doses=2, x=0.26, y=0.50),
                Plant(id="R", species_id="trefoil", plot_id="plot_practice",
                      name="受体株 R（兼容异株·百脉根）", slots=1, pollen_doses=2, x=0.74, y=0.50),
            ],
        )],
        bloom_windows=[w("D", 0, 2), w("R", 0, 2)],
    )
    group = PollinatorGroup(
        id="g_practice", name="练习蜂群", arrival_day=0,
        description="路线：第0天访供体 D 采粉，第2天最后一次落访受体 R。",
        pollinators=[Pollinator(
            id="bee_boundary", name="练习蜂 B0", color="#f9a825",
            route=[VisitPlan(0, "D"), VisitPlan(2, "R")],
        )],
    )
    return Scenario(
        id="practice_boundary",
        name="练习场景：最后一次访问恰好过期",
        description=(
            "供体 D 第 0 天被访并采集花粉，花粉时效 2 天；蜂在第 2 天（恰好等于时效边界）"
            "最后一次落访兼容受体 R。基线应判定过期、无有效连线；只把 pollen_ttl_days "
            "从 2 改为 3（本场景唯一输入改动），同一线路即产生 D→R 有效连线。"
        ),
        species=meadow_species(),
        compatibility=meadow_compatibility(),
        seasons=[season],
        groups=[group],
        pollen_ttl_days=2,
        default_policy="fcfs",
        practice=PracticeSpec(
            mutation_path="pollen_ttl_days",
            base_value=2,
            mutated_value=3,
            label="花粉有效期 2 天 → 3 天（唯一改动）",
        ),
    )


# 小图重走 -----------------------------------------------------------------

def small_graph_expiry() -> Scenario:
    season = Season(
        id="s_small",
        name="小图重走季",
        habitat=Habitat(
            id="h_small", name="小图栖地",
            pollen_ttl_days=2, rain_days=[],
            temperature_c=20.0, wind_ms=1.2,
            note="花粉时效 2 天；路线后半段超过有效期，可逐天重走观察负载失活。",
        ),
        plots=[Plot(
            id="plot_small", name="三株小图：两株同种 + 一株兼容异株",
            x=0.04, y=0.10, w=0.92, h=0.82,
            plants=[
                Plant(id="A1", species_id="clover", plot_id="plot_small",
                      name="同种花 A1（白三叶）", slots=1, pollen_doses=2, x=0.20, y=0.62),
                Plant(id="A2", species_id="clover", plot_id="plot_small",
                      name="同种花 A2（白三叶）", slots=1, pollen_doses=2, x=0.44, y=0.28),
                Plant(id="B1", species_id="trefoil", plot_id="plot_small",
                      name="兼容异株 B1（百脉根）", slots=1, pollen_doses=2, x=0.80, y=0.58),
            ],
        )],
        bloom_windows=[w("A1", 0, 2), w("A2", 0, 2), w("B1", 0, 4)],
    )
    group = PollinatorGroup(
        id="g_route", name="重走路线蜂", arrival_day=0,
        description="路线 A1(第0天采粉) → A2(第1天同种配对) → B1(第3天兼容异株，花粉已超时效)。",
        pollinators=[Pollinator(
            id="bee_replay", name="重走蜂 R1", color="#8e24aa",
            route=[VisitPlan(0, "A1"), VisitPlan(1, "A2"), VisitPlan(3, "B1")],
        )],
    )
    return Scenario(
        id="small_graph_expiry",
        name="小图重走：超过花粉有效期的路线",
        description=(
            "由两株同种花 A1/A2 与一株兼容异株 B1 组成小图。重走路线："
            "A1 第0天采粉，第1天在有效期内完成 A1→A2 同种配对；第3天抵达 B1 时，"
            "两批携带花粉（A1 粉龄3天、A2 粉龄恰好2天）均已达到/超过 2 天时效边界，"
            "尽管 A↔B 相容性成立，仍不能形成有效连线。"
        ),
        species=meadow_species(),
        compatibility=meadow_compatibility(),
        seasons=[season],
        groups=[group],
        pollen_ttl_days=2,
        default_policy="fcfs",
    )


# 策略竞争 -----------------------------------------------------------------

def policy_competition() -> Scenario:
    # 专属三物种结构：X（D/E 花粉源）与 Y（A）、Z（B）都兼容；
    # 但 Y 与 Z 不兼容——P 在 A 上事后采到的 Y 源花粉不能再配 B，
    # 于是 FCFS 的贪心占用会让 B 落空，而全局最优可把 X 源花粉改配 B。
    species = [
        Species(id="cx", name="X 花（D/E 的物种）", color="#42a5f5"),
        Species(id="cy", name="Y 花（受体 A 的物种）", color="#ab47bc"),
        Species(id="cz", name="Z 花（受体 B 的物种）", color="#26a69a"),
    ]
    compatibility = Compatibility(links=[
        {"a": "cx", "b": "cy", "ok": True, "note": "X 花粉可配 A(Y)"},
        {"a": "cx", "b": "cz", "ok": True, "note": "X 花粉可配 B(Z)"},
        {"a": "cy", "b": "cz", "ok": False, "note": "Y 与 Z 不兼容，A 上采集的花粉不能配 B"},
    ])
    season = Season(
        id="s_comp",
        name="末位花位竞争季",
        habitat=Habitat(
            id="h_comp", name="竞争栖地",
            pollen_ttl_days=5, rain_days=[],
            temperature_c=21.0, wind_ms=0.8,
            note="时效充足，差异完全来自花位/剂量竞争与配对策略；Y-Z 物种不兼容。",
        ),
        plots=[Plot(
            id="plot_comp", name="竞争地块（A、B 各仅 1 个有效花位）",
            x=0.04, y=0.10, w=0.92, h=0.82,
            plants=[
                Plant(id="D", species_id="cx", plot_id="plot_comp",
                      name="供体 D（X，P 的花粉源，剂量1）", slots=1, pollen_doses=1, x=0.12, y=0.74),
                Plant(id="E", species_id="cx", plot_id="plot_comp",
                      name="供体 E（X，Q 的花粉源，剂量1）", slots=1, pollen_doses=1, x=0.12, y=0.26),
                Plant(id="A", species_id="cy", plot_id="plot_comp",
                      name="受体 A（Y，唯一花位）", slots=1, pollen_doses=2, x=0.56, y=0.24),
                Plant(id="B", species_id="cz", plot_id="plot_comp",
                      name="受体 B（Z，唯一花位）", slots=1, pollen_doses=2, x=0.56, y=0.76),
            ],
        )],
        bloom_windows=[w("D", 0, 3), w("E", 0, 3), w("A", 0, 3), w("B", 0, 3)],
    )
    g_p = PollinatorGroup(
        id="g_P", name="访花者 P（早访 A，再访 B）", arrival_day=0,
        description="P 第0天在 D 采得 1 剂量 X 花粉；第1天先到 A 占用唯一花位；第2天再到 B 时 X 剂量已耗尽，而在 A 采到的 Y 花粉与 Z(B) 不兼容。",
        pollinators=[Pollinator(
            id="bee_P", name="访花者 P", color="#f9a825",
            route=[VisitPlan(0, "D"), VisitPlan(1, "A"), VisitPlan(2, "B")],
        )],
    )
    g_q = PollinatorGroup(
        id="g_Q", name="访花者 Q（第2天争夺 A）", arrival_day=0,
        description="Q 第0天在 E 采得 1 剂量 X 花粉，第2天抵达 A；FCFS 下 A 已被 P 占用，配对最优下 Q→A、P 的 X 花粉改配 B。",
        pollinators=[Pollinator(
            id="bee_Q", name="访花者 Q", color="#1e88e5",
            route=[VisitPlan(0, "E"), VisitPlan(2, "A")],
        )],
    )
    return Scenario(
        id="policy_competition",
        name="竞争对照：先到先得 vs 配对最优",
        description=(
            "A(Y)、B(Z) 各只有一个可授粉花位；X 花粉同时兼容 A 与 B，而 Y 花粉不兼容 B。"
            "P 携带仅 1 剂量的 D 源 X 花粉且路线先 A 后 B，Q 携带 E 源 X 花粉在第2天争夺 A。"
            "FCFS：P 第1天占用 A 并耗尽 X 剂量，第2天 B 因无可用兼容花粉落空，Q 面对已满的 A：仅 1 条连线 D→A。"
            "配对最优在全局容量约束下重排：P 的 X 花粉配给 B（D→B）、Q 的 X 花粉配给 A（E→A）：共 2 条连线。"
        ),
        species=species,
        compatibility=compatibility,
        seasons=[season],
        groups=[g_p, g_q],
        pollen_ttl_days=5,
        default_policy="fcfs",
    )


# 两片错时开花的草地（旗舰样例） -------------------------------------------

def _staggered_combos() -> list[BloomCombo]:
    all_plants_s1 = ["E1", "E2", "E3", "L1", "L2", "L3", "L4"]
    all_plants_s2 = list(all_plants_s1)

    overlap_s1 = [w(p, 0, 8) for p in all_plants_s1]
    overlap_s2 = [w(p, 0, 8) for p in all_plants_s2]

    # 反向错时：早花地块改到晚花期，晚花地块改到早花期
    reversed_s1 = [
        w("E1", 5, 8), w("E2", 5, 8), w("E3", 5, 7),
        w("L1", 0, 3), w("L2", 0, 3), w("L3", 0, 4), w("L4", 0, 2),
    ]
    reversed_s2 = [
        w("E1", 5, 8), w("E2", 5, 8), w("E3", 5, 6),
        w("L1", 0, 3), w("L2", 0, 3), w("L3", 0, 4), w("L4", 0, 2),
    ]
    return [
        BloomCombo(
            id="combo_overlap", name="花期重叠组合（两片草地同期开花）",
            description="所有植株在第0–8天同期开花，错时屏障消失，连线数量显著增加。",
            windows_by_season={"s_2024": overlap_s1, "s_2025": overlap_s2},
        ),
        BloomCombo(
            id="combo_reversed", name="反向错时组合（早晚花期互换）",
            description="早花地块改为晚开、晚花地块改为早开，原有路线与花期窗口大面积错位。",
            windows_by_season={"s_2024": reversed_s1, "s_2025": reversed_s2},
        ),
    ]


def staggered_meadows() -> Scenario:
    season_2024 = Season(
        id="s_2024",
        name="第一季 · 2024 晴暖错时",
        habitat=Habitat(
            id="h_2024", name="2024 春 · 晴暖微风",
            pollen_ttl_days=4, rain_days=[],
            temperature_c=22.5, wind_ms=1.4,
            note="晴暖微风，花粉寿命较长，当季时效 4 天，无雨日；早草地第0–4天、晚草地第3–8天错时重叠。",
        ),
        plots=meadow_plots(),
        bloom_windows=[
            w("E1", 0, 4), w("E2", 0, 4), w("E3", 0, 3),
            w("L1", 3, 8), w("L2", 3, 8), w("L3", 4, 8), w("L4", 3, 8),
        ],
    )
    season_2025 = Season(
        id="s_2025",
        name="第二季 · 2025 湿润多雨",
        habitat=Habitat(
            id="h_2025", name="2025 春 · 湿润多风",
            pollen_ttl_days=2, rain_days=[2, 6],
            temperature_c=18.0, wind_ms=3.2,
            note="湿润多风：当季花粉时效缩短为 2 天；第 2、6 天为雨日，访花活动取消。"
                 "早草地第0–2天、晚草地第5–8天，花期完全错开且间隔超过花粉时效。",
        ),
        plots=meadow_plots(),
        bloom_windows=[
            w("E1", 0, 2), w("E2", 0, 2), w("E3", 0, 1),
            w("L1", 5, 8), w("L2", 5, 8), w("L3", 5, 8), w("L4", 6, 8),
        ],
    )

    resident = PollinatorGroup(
        id="g_resident", name="常驻蜂群（本地意蜂 B1–B4）", arrival_day=0,
        description="随季初释放的常驻访花群，路线跨两片错时草地。",
        pollinators=[
            Pollinator(id="B1", name="意蜂 B1", color="#f9a825", route=[
                VisitPlan(0, "E1"), VisitPlan(1, "E2"), VisitPlan(2, "E3"),
                VisitPlan(3, "L1"), VisitPlan(5, "L3"), VisitPlan(7, "L2"),
            ]),
            Pollinator(id="B2", name="意蜂 B2", color="#fb8c00", route=[
                VisitPlan(0, "E2"), VisitPlan(1, "E1"),
                VisitPlan(3, "L1"), VisitPlan(6, "L2"),
            ]),
            Pollinator(id="B3", name="意蜂 B3", color="#fdd835", route=[
                VisitPlan(5, "L3"), VisitPlan(8, "L2"),
            ]),
            Pollinator(id="B4", name="意蜂 B4（长途跨期）", color="#ffb300", route=[
                VisitPlan(0, "E1"), VisitPlan(6, "L3"),
            ]),
        ],
    )
    swarm = PollinatorGroup(
        id="g_swarm_last", name="末日新蜂群（第8天抵达 S1/S2）", arrival_day=8,
        description="花期最后一天（第8天）抵达的新蜂群；S1 经 L2 采粉后落访 L4，"
                    "S2 经 L1 采粉后争夺 L4 的唯一花位。",
        pollinators=[
            Pollinator(id="S1", name="新蜂 S1", color="#ec407a", route=[
                VisitPlan(8, "L2"), VisitPlan(8, "L4"),
            ]),
            Pollinator(id="S2", name="新蜂 S2", color="#d81b60", route=[
                VisitPlan(8, "L1"), VisitPlan(8, "L4"),
            ]),
        ],
    )

    return Scenario(
        id="staggered_meadows",
        name="两片错时开花的草地（独立样例）",
        description=(
            "把两片错时开花的草地缩为西坡早花、东坡晚花两个地块、共 7 株花。"
            "逐季（2024 晴暖 / 2025 多雨）读出有效授粉连线并回看当季生效的栖地条件；"
            "可更换花期组合、释放常驻蜂群与花期最后一天抵达的新蜂群；"
            "所有结实均可经种子→访花→花粉负载→供体回查。该场景可存为独立样例，重开后回查输出。"
        ),
        species=meadow_species(),
        compatibility=meadow_compatibility(),
        seasons=[season_2024, season_2025],
        groups=[resident, swarm],
        pollen_ttl_days=3,
        default_policy="fcfs",
        combos=_staggered_combos(),
    )


# 重复访问反馈（账本认领练习的简单样例） -------------------------------------

def duplicate_visit_feedback() -> Scenario:
    """一份花粉被重复访花回执触发多次结实的最小反馈样例。

    路线只有 3 个真实访花事件：第0天访供体 D（白三叶，2 个花粉剂量槽）采粉；
    第1天 D→R2（野豌豆，与白三叶兼容）合法结实；第2天（所有花的花期末日）
    末次访花 D→R1（百脉根，与白三叶兼容、与 R2 野豌豆不兼容）占用 R1 第 1
    花位并消耗 D 的最后一个剂量槽。复盘脚本会在花期关闭同刻重送末次访花，
    并演示账本去重、撤回补偿与收获。
    """
    fb_species = [
        Species(id="clover", name="白车轴草（供体 D 的物种）", color="#7cb342"),
        Species(id="trefoil", name="百脉根（末次受体 R1）", color="#ffb300"),
        Species(id="vetch", name="野豌豆（另一株受体 R2）", color="#7e57c2"),
    ]
    fb_compat = Compatibility(links=[
        {"a": "clover", "b": "trefoil", "ok": True, "note": "白三叶花粉可配百脉根 R1"},
        {"a": "clover", "b": "vetch", "ok": True, "note": "白三叶花粉可配野豌豆 R2"},
        {"a": "vetch", "b": "trefoil", "ok": False, "note": "R2 上采集的野豌豆花粉不能配 R1"},
    ])
    season = Season(
        id="s_fb",
        name="反馈季 · 重复访问账本",
        habitat=Habitat(
            id="h_fb", name="反馈练习栖地",
            pollen_ttl_days=4, rain_days=[],
            temperature_c=21.0, wind_ms=1.0,
            note="晴暖无雨、花粉时效 4 天；三株花同在第 0–2 天开花，第 2 天为花期关闭日。",
        ),
        plots=[Plot(
            id="plot_fb", name="反馈地块（供体 D + 受体 R1/R2）",
            x=0.05, y=0.12, w=0.90, h=0.80,
            plants=[
                Plant(id="D", species_id="clover", plot_id="plot_fb",
                      name="供体株 D（白三叶 · 2 个花粉剂量槽）", slots=1, pollen_doses=2,
                      x=0.18, y=0.52),
                Plant(id="R1", species_id="trefoil", plot_id="plot_fb",
                      name="末次受体 R1（百脉根 · 2 个花位）", slots=2, pollen_doses=2,
                      x=0.72, y=0.30),
                Plant(id="R2", species_id="vetch", plot_id="plot_fb",
                      name="另一株受体 R2（野豌豆 · 唯一花位）", slots=1, pollen_doses=2,
                      x=0.74, y=0.74),
            ],
        )],
        bloom_windows=[w("D", 0, 2), w("R1", 0, 2), w("R2", 0, 2)],
    )
    group = PollinatorGroup(
        id="g_fb", name="反馈蜂群（单只访花者 F1）", arrival_day=0,
        description="路线：第0天 D 采粉 → 第1天 R2 结实 → 第2天花期末日末次落访 R1。",
        pollinators=[Pollinator(
            id="bee_fb", name="反馈蜂 F1", color="#ec407a",
            route=[VisitPlan(0, "D"), VisitPlan(1, "R2"), VisitPlan(2, "R1")],
        )],
    )
    return Scenario(
        id="duplicate_visit_feedback",
        name="重复访问反馈：一份花粉不得多次结实（账本样例）",
        description=(
            "最小复现样例：同一末次访花事件在花期关闭同刻被通知总线重送。"
            "旧实现没有事件身份账本，把重送当成新访花/重发成功回执，令 D 花粉的"
            "同一剂量槽第二次结实、重复多算 R1 花位；修补后访问事件先由花株账本按"
            "事件 UID 认领（重送只返回既有认领），果实系统在收获时才按真正受粉的"
            "花位生成种子。撤回末次访花后，其种子谱系与 R1 花位占用一起补偿消退，"
            "另一株 R2 已形成的果实（D→R2）不受影响。"
        ),
        species=fb_species,
        compatibility=fb_compat,
        seasons=[season],
        groups=[group],
        pollen_ttl_days=4,
        default_policy="fcfs",
    )


BUILTIN_SCENARIOS: dict[str, Scenario] = {
    "practice_boundary": practice_boundary(),
    "small_graph_expiry": small_graph_expiry(),
    "policy_competition": policy_competition(),
    "staggered_meadows": staggered_meadows(),
    "duplicate_visit_feedback": duplicate_visit_feedback(),
}

# 样例库默认落盘的场景
SAMPLE_SCENARIO_IDS = ["staggered_meadows", "duplicate_visit_feedback",
                       "small_graph_expiry", "policy_competition"]


def get_scenario(scenario_id: str) -> Scenario:
    if scenario_id not in BUILTIN_SCENARIOS:
        raise KeyError(f"未知内置场景: {scenario_id}（可选: {sorted(BUILTIN_SCENARIOS)}）")
    return BUILTIN_SCENARIOS[scenario_id]


def scenario_summaries() -> list[dict]:
    return [
        {
            "id": s.id,
            "name": s.name,
            "description": s.description,
            "seasons": len(s.seasons),
            "groups": len(s.groups),
            "plants": sum(len(season.all_plants()) for season in s.seasons),
            "default_policy": s.default_policy,
            "combos": [c.to_dict() for c in s.combos],
            "practice": s.practice.to_dict() if s.practice else None,
        }
        for s in BUILTIN_SCENARIOS.values()
    ]


def clone_with_ttl(scenario: Scenario, ttl_days: int) -> Scenario:
    """深拷贝场景并只修改场景级花粉时效这一处输入。"""
    cloned = copy.deepcopy(scenario)
    cloned.pollen_ttl_days = ttl_days
    return cloned
