"""授粉配对项目：错时开花草地、访花者竞争、花粉时效与供体可追溯。

模块划分：
- model:    场景领域模型（草地/地块/植株/花期/栖地/访花群/兼容性）
- engine:   逐日仿真与配对（先到先得 / 配对最优）
- reference: 独立参照实现与结果审计
- scenarios: 内置练习与样例场景
- samples:  独立样例的存取
- practice: 练习场景的独立断言
- web:      独立图形入口（标准库 HTTP + 单页画布）
"""

SCHEMA_VERSION = "pollination-scenario/1"
RESULT_VERSION = "pollination-result/1"

POLICY_FCFS = "fcfs"
POLICY_OPTIMAL = "optimal"
POLICIES = (POLICY_FCFS, POLICY_OPTIMAL)

__all__ = [
    "SCHEMA_VERSION",
    "RESULT_VERSION",
    "POLICY_FCFS",
    "POLICY_OPTIMAL",
    "POLICIES",
]
