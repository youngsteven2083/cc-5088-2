#!/usr/bin/env python3
"""pollination 项目的独立测试（无 pytest 依赖）。

直接运行：``python3 tests/test_pollination.py``
由 ``run_tests.py`` 以 runpy 方式调用时同样适用。
覆盖：花粉时效边界、场景 JSON 往返、引擎 vs 独立参照（5 场景 × 2 策略）、
审计不变量、练习断言报告（含花株账本复盘 17 项）、种子回查链、样例存取往返、
落盘产物一致性、账本复盘 HTTP API、GUI HTTP 服务冒烟、CLI 入口。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pollination.model import pollen_is_fresh, Scenario  # noqa: E402
from pollination.scenarios import BUILTIN_SCENARIOS, get_scenario  # noqa: E402
from pollination.engine import run_scenario  # noqa: E402
from pollination.reference import compare_result, audit_result  # noqa: E402
from pollination.practice import run_practice_report  # noqa: E402
from pollination import samples as samples_mod  # noqa: E402
from pollination.web import build_server  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(condition), detail))
    mark = "PASS" if condition else "FAIL"
    line = f"[{mark}] {name}"
    if not condition and detail:
        line += f"  -> {detail}"
    print(line)


def test_freshness_boundary() -> None:
    print("\n== 花粉时效边界（age == ttl 即过期） ==")
    check("age=0 < ttl=2 新鲜", pollen_is_fresh(0, 2) is True)
    check("age=1 < ttl=2 新鲜", pollen_is_fresh(1, 2) is True)
    check("age=2 == ttl=2 恰好过期", pollen_is_fresh(2, 2) is False)
    check("age=3 > ttl=2 过期", pollen_is_fresh(3, 2) is False)
    check("负粉龄非法", pollen_is_fresh(-1, 2) is False)
    check("ttl=1 时 age=1 过期", pollen_is_fresh(1, 1) is False)


def test_scenario_roundtrip() -> None:
    print("\n== 场景 JSON 序列化往返 ==")
    for sid, sc in BUILTIN_SCENARIOS.items():
        data = sc.to_dict()
        rebuilt = Scenario.from_dict(data)
        check(f"{sid} to_dict/from_dict 一致", rebuilt.to_dict() == data)


def test_engine_matches_reference_and_audit() -> None:
    print("\n== 引擎 vs 独立参照 + 审计不变量（5 场景 × 2 策略） ==")
    for sid in BUILTIN_SCENARIOS:
        sc = get_scenario(sid)
        for policy in ("fcfs", "optimal"):
            result = run_scenario(sc, policy=policy)
            cmp_ = compare_result(sc, result)
            problems = audit_result(sc, result)
            check(
                f"参照逐连线一致 {sid}/{policy}",
                cmp_["match"],
                f"engine={cmp_['engine_count']} ref={cmp_['reference_count']} "
                f"only_engine={cmp_['only_in_engine']} only_ref={cmp_['only_in_reference']}",
            )
            check(f"审计无问题 {sid}/{policy}", not problems, "; ".join(problems[:5]))


def test_practice_report() -> None:
    print("\n== 练习场景独立断言报告 ==")
    report = run_practice_report()
    passed = sum(1 for a in report["assertions"] if a["ok"])
    check("练习报告 all_passed", report["all_passed"], f"{passed}/{len(report['assertions'])}")
    check("练习断言数量为 46（含账本复盘 17 项）", len(report["assertions"]) == 46, str(len(report["assertions"])))
    base_keys = [tuple(k) for k in report["comparison"]["base_edge_keys"]]
    mut_keys = [tuple(k) for k in report["comparison"]["mutated_edge_keys"]]
    check("基线（TTL=2）零连线", base_keys == [], str(base_keys))
    check(
        "单改 TTL=3 后仅 D→R 一条",
        mut_keys == [("s_practice", 2, "bee_boundary", "D", "R")],
        str(mut_keys),
    )
    changed = report["mutated"].get("changed_paths")
    check("唯一改动路径为 pollen_ttl_days 2→3",
          changed == [{"path": "pollen_ttl_days", "base": 2, "mutated": 3}], str(changed))


def test_seed_traceability() -> None:
    print("\n== 每次结实均可回查供体 ==")
    sc = get_scenario("staggered_meadows")
    result = run_scenario(sc, policy="fcfs")
    seeds = result.all_seeds()
    check("旗舰场景存在种子", len(seeds) >= 10, f"seeds={len(seeds)}")
    bad: list[str] = []
    for seed in seeds:
        chain = result.trace_seed(seed.seed_id)
        if not (chain.get("seed") and chain.get("edge") and chain.get("visit") and chain.get("pollen_load")):
            bad.append(f"{seed.seed_id}: 链条缺环")
            continue
        seed_data = chain["seed"]
        edge_data = chain["edge"]
        visit_data = chain["visit"]
        load_data = chain["pollen_load"]
        lines = chain.get("chain", [])
        if seed_data["donor_plant_id"] != edge_data["donor_plant_id"]:
            bad.append(f"{seed.seed_id}: 种子供体与连线不一致")
        if load_data["source_plant_id"] != edge_data["donor_plant_id"]:
            bad.append(f"{seed.seed_id}: 花粉负载来源不等于连线供体")
        if visit_data["visit_id"] != edge_data["visit_id"]:
            bad.append(f"{seed.seed_id}: 访花与连线不一致")
        if len(lines) != 4 or seed_data["donor_plant_name"] not in lines[1]:
            bad.append(f"{seed.seed_id}: 中文追溯链未指向供体名称")
    check("全部种子拥有 种子→连线→访花→负载→供体 链条", not bad, "; ".join(bad[:5]))

    # 竞争场景最优策略的关键分歧也可追溯
    comp = run_scenario(get_scenario("policy_competition"), policy="optimal")
    keys = {e.key() for e in comp.all_edges()}
    check("竞争场景最优解含 D→B 与 E→A",
          {("s_comp", 2, "bee_P", "D", "B"), ("s_comp", 2, "bee_Q", "E", "A")} <= keys,
          str(sorted(keys)))


def test_sample_roundtrip_tempdir() -> None:
    print("\n== 独立样例保存/列表/重开往返（临时目录） ==")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        sc = get_scenario("staggered_meadows")
        path = samples_mod.save_sample("测试样例-往返", sc, samples_directory=tmp_dir, policy="fcfs")
        check("样例文件写入", path.is_file() and path.name.endswith(".json"), str(path))

        items = samples_mod.list_samples(tmp_dir)
        check("列表含 1 个样例且有连线统计",
              len(items) == 1 and items[0]["edge_count"] >= 10 and items[0]["reference_match"] is True,
              str(items))

        env = samples_mod.load_sample("测试样例-往返", samples_directory=tmp_dir)
        check("信封格式 pollination-sample/1", env.get("format") == samples_mod.SAMPLE_FORMAT)
        check("信封内嵌参照一致", env["reference_check"]["match"] is True)
        check("信封审计问题为空", env["audit_problems"] == [])

        reopened = Scenario.from_dict(env["scenario"])
        reproduced = run_scenario(reopened, policy=env["result"]["policy"])
        saved_count = sum(len(s["edges"]) for s in env["result"]["seasons"])
        check("重开场景重算连线数与存档输出一致",
              len(reproduced.all_edges()) == saved_count,
              f"recomputed={len(reproduced.all_edges())} saved={saved_count}")

        env_by_path = samples_mod.load_sample(path)
        check("支持按文件路径打开", env_by_path["scenario_id"] == "staggered_meadows")


def test_seeded_artifacts() -> None:
    print("\n== 仓库内已生成产物（samples/ 与 reference/） ==")
    sample_path = None
    samples_dir = ROOT / "samples"
    if samples_dir.is_dir():
        for candidate in sorted(samples_dir.glob("*.json")):
            try:
                head = json.loads(candidate.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            if head.get("scenario_id") == "staggered_meadows":
                sample_path = candidate
                break
    if sample_path is not None:
        env = json.loads(sample_path.read_text(encoding="utf-8"))
        check(f"旗舰样例产物存在（{sample_path.name}）", env.get("format") == samples_mod.SAMPLE_FORMAT)
        check("旗舰样例参照一致", env.get("reference_check", {}).get("match") is True)
        check("旗舰样例审计为空", env.get("audit_problems") == [])
        sc = Scenario.from_dict(env["scenario"])
        res = run_scenario(sc, policy=env["result"].get("policy", "fcfs"),
                           combo_id=env["result"].get("combo_id"))
        current_keys = sorted(tuple(k) for k in (e.key() for e in res.all_edges()))
        saved_keys = sorted(
            tuple([e["season_id"], e["day"], e["pollinator_id"], e["donor_plant_id"], e["recipient_plant_id"]])
            for s in env["result"]["seasons"] for e in s["edges"]
        )
        check("旗舰样例输出与当前代码逐连线一致", current_keys == saved_keys,
              f"current={len(current_keys)} saved={len(saved_keys)}")
    else:
        print("[SKIP] samples/staggered_meadows.json 不存在（运行 python3 -m pollination.cli seed-samples 生成）")

    ref_path = ROOT / "reference" / "expected_edges.json"
    if ref_path.is_file():
        artifact = json.loads(ref_path.read_text(encoding="utf-8"))
        cases = artifact.get("cases", [])
        check("参照产物格式", artifact.get("format") == "pollination-reference/1")
        check("参照产物覆盖 5 场景 × 2 策略 = 10 例", len(cases) == 10, f"cases={len(cases)}")
        bad = [c for c in cases if not (c.get("match") and not c.get("audit_problems"))]
        check("参照产物全部 match 且审计干净", not bad,
              "; ".join(f"{c.get('scenario_id')}/{c.get('policy')}" for c in bad))
    else:
        print("[SKIP] reference/expected_edges.json 不存在（运行 python3 run_reference.py 生成）")


def test_web_server_smoke() -> None:
    print("\n== GUI HTTP 服务冒烟（随机端口） ==")
    httpd = build_server(0)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        def get(path: str) -> tuple[int, bytes]:
            with urllib.request.urlopen(base + path, timeout=10) as resp:
                return resp.status, resp.read()

        status, body = get("/api/health")
        health = json.loads(body.decode("utf-8"))
        check("GET /api/health", status == 200 and health.get("ok") is True, body.decode()[:200])

        status, body = get("/api/scenarios")
        scenarios = json.loads(body.decode("utf-8"))["scenarios"]
        check("GET /api/scenarios 返回 5 个场景", len(scenarios) == 5, str([s["id"] for s in scenarios]))
        check("场景列表含重复访问反馈账本样例",
              any(s["id"] == "duplicate_visit_feedback" for s in scenarios),
              str([s["id"] for s in scenarios]))

        status, body = get("/api/ledger/scripts")
        scripts = json.loads(body.decode("utf-8"))["scripts"]
        check("GET /api/ledger/scripts 返回 3 个复盘脚本",
              status == 200 and [s["id"] for s in scripts]
              == ["duplicate_feedback", "meadow_redeliver", "ledger_timeline"],
              body.decode()[:200])

        replay_payload = json.dumps({"script_id": "duplicate_feedback",
                                    "order": "receipt_first"}).encode("utf-8")
        req_replay = urllib.request.Request(base + "/api/ledger/replay", data=replay_payload,
                                              headers={"Content-Type": "application/json"},
                                              method="POST")
        with urllib.request.urlopen(req_replay, timeout=60) as resp:
            replay = json.loads(resp.read().decode("utf-8"))
        check("POST /api/ledger/replay 简单脚本终态仅 R2 连线",
              replay["format"] == "pollination-ledger/1"
              and replay["main_summary"]["edge_keys"] == [["s_fb", 1, "bee_fb", "D", "R2"]]
              and replay["order_identical"] is True
              and replay["clean_patched"]["reference_match"] is True
              and replay["legacy"]["fails_as_expected"] is True
              and len(replay["steps"]) == 7,
              f"keys={replay['main_summary']['edge_keys']} steps={len(replay['steps'])}")
        redeliver = next(s for s in replay["steps"] if s["op"]["op"] == "redeliver")
        check("复盘响应含逐步快照与重送幂等回执",
              redeliver["receipts"][-1]["outcome"] == "duplicate"
              and {"slot_board", "dose_board", "diff", "claims"} <= set(replay["steps"][1].keys()),
              redeliver["receipts"][-1]["outcome"])

        meadow_payload = json.dumps({"script_id": "meadow_redeliver",
                                     "season_id": "s_2024",
                                     "order": "close_first"}).encode("utf-8")
        req_meadow = urllib.request.Request(base + "/api/ledger/replay", data=meadow_payload,
                                            headers={"Content-Type": "application/json"},
                                            method="POST")
        with urllib.request.urlopen(req_meadow, timeout=60) as resp:
            meadow_replay = json.loads(resp.read().decode("utf-8"))
        check("POST /api/ledger/replay 草地 2024 close_first：8 边参照一致、旧实现失败",
              meadow_replay["main_summary"]["active_edges"] == 8
              and meadow_replay["clean_patched"]["reference_match"] is True
              and meadow_replay["order_identical"] is True
              and meadow_replay["legacy"]["duplicate_count"] == 1
              and any(v["code"] == "slot_double_occupancy"
                      for v in meadow_replay["legacy"]["violations"]),
              f"edges={meadow_replay['main_summary']['active_edges']} "
              f"legacy={meadow_replay['legacy']['edge_count']}")

        status, body = get("/api/scenario/small_graph_expiry")
        small_scenario = json.loads(body.decode("utf-8"))["scenario"]
        check("GET /api/scenario/small_graph_expiry",
              status == 200 and small_scenario["id"] == "small_graph_expiry"
              and small_scenario["seasons"][0]["habitat"]["pollen_ttl_days"] == 2)

        # 中文文件名的内置样例经 URL 编码后可打开
        flagship_file = next(
            (s["file"] for s in samples_mod.list_samples() if s["scenario_id"] == "staggered_meadows"),
            None,
        )
        if flagship_file:
            from urllib.parse import quote
            status, body = get(f"/api/sample/{quote(flagship_file)}")
            env = json.loads(body.decode("utf-8"))
            check("GET /api/sample/<中文名> 重开旗舰样例",
                  status == 200 and env["scenario_id"] == "staggered_meadows"
                  and env["reference_check"]["match"] is True, flagship_file)
        else:
            check("GET /api/sample/<中文名> 重开旗舰样例", False, "samples/ 中无旗舰样例")

        status, body = get("/app.js")
        check("GET /app.js 静态资源", status == 200 and b"drawMap" in body and b"init()" in body)

        status, body = get("/")
        check("GET / 返回图形入口 HTML", status == 200 and "授粉配对工作台".encode("utf-8") in body)

        payload = json.dumps({
            "scenario": get_scenario("practice_boundary").to_dict(),
            "policy": "fcfs",
        }).encode("utf-8")
        req = urllib.request.Request(base + "/api/simulate", data=payload,
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            sim = json.loads(resp.read().decode("utf-8"))
        edge_count = sum(len(s["edges"]) for s in sim["result"]["seasons"])
        check("POST /api/simulate 练习基线 0 连线", edge_count == 0, f"edges={edge_count}")
        check("POST /api/simulate 附带参照一致", sim["reference"]["match"] is True)
        check("POST /api/simulate 审计为空", sim["audit_problems"] == [])

        with urllib.request.urlopen(base + "/api/practice", timeout=30) as resp:
            report = json.loads(resp.read().decode("utf-8"))
        check("GET /api/practice 全通过", report["all_passed"] is True)

        req_run = urllib.request.Request(base + "/api/practice/run", data=b"{}",
                                         headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req_run, timeout=60) as resp:
            rerun = json.loads(resp.read().decode("utf-8"))
        check("POST /api/practice/run 重新断言全通过", rerun["all_passed"] is True)

        with urllib.request.urlopen(base + "/api/reference", timeout=60) as resp:
            overview = json.loads(resp.read().decode("utf-8"))
        check("GET /api/reference 总览 all_ok", overview["all_ok"] is True)
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_cli_entrypoints() -> None:
    print("\n== CLI 入口子进程冒烟 ==")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env["PYTHONNOUSERSITE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-m", "pollination.cli", "list"],
        cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=60,
    )
    check("`python -m pollination.cli list` 退出 0", proc.returncode == 0, proc.stderr[-400:])
    check("CLI 列出旗舰场景", "staggered_meadows" in proc.stdout, proc.stdout[-300:])

    proc_replay = subprocess.run(
        [sys.executable, "-m", "pollination.cli", "replay", "duplicate_feedback"],
        cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120,
    )
    check("`cli replay duplicate_feedback` 退出 0 且复盘结论通过",
          proc_replay.returncode == 0 and "全部断言通过" in proc_replay.stdout
          and "fails_as_expected=True" in proc_replay.stdout,
          (proc_replay.stderr[-400:] + proc_replay.stdout[-500:]))

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "reference.json"
        proc = subprocess.run(
            [sys.executable, "-m", "pollination.cli", "reference", "--out", str(out)],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120,
        )
        check("`cli reference --out` 退出 0", proc.returncode == 0, proc.stderr[-400:])
        if out.is_file():
            artifact = json.loads(out.read_text(encoding="utf-8"))
            check("CLI 参照产物 10 例全 match",
                  len(artifact.get("cases", [])) == 10
                  and all(c["match"] and not c["audit_problems"] for c in artifact["cases"]))
        else:
            check("CLI 参照产物文件写出", False, str(out))


def main() -> int:
    tests = [
        test_freshness_boundary,
        test_scenario_roundtrip,
        test_engine_matches_reference_and_audit,
        test_practice_report,
        test_seed_traceability,
        test_sample_roundtrip_tempdir,
        test_seeded_artifacts,
        test_web_server_smoke,
        test_cli_entrypoints,
    ]
    for test in tests:
        try:
            test()
        except Exception as exc:  # 单个测试套件异常不应吞掉其余测试
            import traceback
            check(f"{test.__name__} 执行异常", False, f"{type(exc).__name__}: {exc}\n{traceback.format_exc()[-600:]}")

    total = len(CHECKS)
    failed = [c for c in CHECKS if not c[1]]
    print("\n" + "=" * 72)
    print(f"独立测试结果：{total - len(failed)}/{total} 通过")
    if failed:
        print("失败项：")
        for name, _, detail in failed:
            print(f"  - {name} {('| ' + detail) if detail else ''}")
    print("=" * 72)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
